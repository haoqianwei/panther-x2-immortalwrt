#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
. config/versions.env
LAN_IP=${LAN_IP:-192.168.1.250}
LAN_GW=${LAN_GW:-192.168.1.1}
ROOTFS_PARTSIZE=${ROOTFS_PARTSIZE:-192}
target=image
if (( $# )); then
    [[ $# == 1 && $1 == --check-packages ]] || { echo "Usage: $0 [--check-packages]" >&2; exit 2; }
    target=manifest
fi
if [[ $target == image && -e out ]]; then
    echo 'Move the previous out/ before building.' >&2
    exit 1
fi
if [[ ! "${IB_TAG:-}" =~ ^ib-[0-9]+\.[0-9]+$ || ! "${IB_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "Set IB_TAG and IB_SHA256 in config/versions.env from the same Panther X2 ImageBuilder release." >&2
    exit 1
fi
if [[ ! "${OPENCLASH_TAG:-}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ||
      ! "${OPENCLASH_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "Set OPENCLASH_TAG and OPENCLASH_SHA256 in config/versions.env." >&2
    exit 1
fi
if [[ $target == image ]] && [[ ! "${MIHOMO_VER:-}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ||
      ! "${MIHOMO_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "Set MIHOMO_VER and MIHOMO_SHA256 in config/versions.env." >&2
    exit 1
fi

sha256_check() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum -c -
    else
        shasum -a 256 -c -
    fi
}

fetch() {
    curl -fsSL --retry 3 "$1" -o "$2"
    echo "$3  $2" | sha256_check
}

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
ib="$tmp/imagebuilder"
mkdir "$ib"
if [[ $target == image ]]; then
    python3 scripts/configure.py "$tmp" "$LAN_IP" "$LAN_GW"
fi

release="https://github.com/haoqianwei/panther-x2-imagebuilder/releases/download/$IB_TAG"
fetch "$release/imagebuilder.tar.zst" "$tmp/imagebuilder.tar.zst" "$IB_SHA256"
zstd -dc "$tmp/imagebuilder.tar.zst" | tar -xf - --strip-components=1 -C "$ib"
for key in USE_APK SIGNATURE_CHECK TARGET_rockchip_armv8_DEVICE_panther_x2 TARGET_ROOTFS_EXT4FS; do
    grep -Fx "CONFIG_$key=y" "$ib/.config" || { echo "Incompatible ImageBuilder: $key" >&2; exit 1; }
done

grep -q '/luci/packages.adb$' "$ib/repositories" || { echo 'Missing APK repositories' >&2; exit 1; }
if grep -E '^[^#].*/(targets/|video/packages[.]adb)' "$ib/repositories"; then
    echo 'Unexpected remote target or video repository' >&2
    exit 1
fi

# Parse only the expected fields. Never source downloaded shell code.
IMMORTAL_TAG=$(sed -n 's/^IMMORTAL_TAG=//p' "$ib/versions.env")
IMMORTAL_COMMIT=$(sed -n 's/^IMMORTAL_COMMIT=//p' "$ib/versions.env")
KERNEL_VERSION=$(sed -n 's/^KERNEL_VERSION=//p' "$ib/versions.env")
if [[ ! $IMMORTAL_TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ||
      ! $IMMORTAL_COMMIT =~ ^[0-9a-f]{40}$ ||
      ! $KERNEL_VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo 'Invalid ImageBuilder version metadata' >&2
    exit 1
fi

apk="luci-app-openclash-${OPENCLASH_TAG#v}.apk"
fetch "https://github.com/vernesong/OpenClash/releases/download/$OPENCLASH_TAG/$apk" \
    "$tmp/$apk" "$OPENCLASH_SHA256"
# Sign only the checksum-verified APK with this build's temporary key.
# An explicit path pins the file even if LuCI offers the same name and version.
make -C "$ib" _check_keys
"$ib/staging_dir/host/bin/apk" adbsign --allow-untrusted --sign "$ib/keys/local-private-key.pem" "$tmp/$apk"
packages=$(awk -v file="$tmp/$apk" 'NF && $1 !~ /^#/ {print ($1 == "luci-app-openclash" ? file : $1)}' \
    config/panther-x2.config | paste -sd ' ' -)

args=(PROFILE=panther_x2 PACKAGES="$packages")
if [[ $target == image ]]; then
    args+=(FILES="$tmp/files" ROOTFS_PARTSIZE="$ROOTFS_PARTSIZE")
    tag=$IMMORTAL_TAG-${REVISION:-local}
    if [[ -n ${GITHUB_OUTPUT:-} ]]; then echo "tag=$tag" >> "$GITHUB_OUTPUT"; fi

    fetch "https://github.com/MetaCubeX/mihomo/releases/download/$MIHOMO_VER/mihomo-linux-arm64-$MIHOMO_VER.gz" \
        "$tmp/meta.gz" "$MIHOMO_SHA256"
    core="$tmp/files/etc/openclash/core"
    mkdir -p "$core"
    gzip -dc "$tmp/meta.gz" > "$core/clash_meta"
    chmod 755 "$core/clash_meta"
    python3 scripts/verify.py --check-elf "$core/clash_meta"
fi

make -C "$ib" "$target" "${args[@]}" 2>&1 | tee "$tmp/build.log"
if grep -E '(^|[[:space:]])ERROR:' "$tmp/build.log"; then exit 1; fi
test -s "$ib/packages/packages.adb"

bin="$ib/bin/targets/rockchip/armv8"
manifest="$tmp/manifest.txt"
if [[ $target == manifest ]]; then
    grep -E '^[^ ]+ - [^ ]+$' "$tmp/build.log" > "$manifest"
else
    shopt -s nullglob
    manifests=("$bin"/*.manifest)
    [[ ${#manifests[@]} == 1 ]] || { ls -l "$bin"; exit 1; }
    cp "${manifests[0]}" "$manifest"
fi

python3 scripts/verify.py --manifest "$manifest" --packages config/panther-x2.config \
    --openclash-tag "$OPENCLASH_TAG" --kernel-version "$KERNEL_VERSION"
kernel=$(awk '$1=="kernel"{print $NF}' "$manifest")
if [[ ! -s "$ib/packages/kernel-$kernel.apk" ]]; then
    echo "Missing ImageBuilder kernel package for ABI $kernel" >&2
    exit 1
fi
openclash=$(awk '$1=="luci-app-openclash"{print $NF}' "$manifest")
if [[ $target == manifest ]]; then exit 0; fi

install=("$bin"/*-panther_x2-ext4-emmc.img)
upgrade=("$bin"/*-panther_x2-ext4-sysupgrade.tar)
if [[ ${#install[@]} != 1 || ${#upgrade[@]} != 1 ]]; then
    echo 'Expected one Panther X2 emmc.img and one sysupgrade.tar' >&2
    ls -l "$bin" >&2
    exit 1
fi

python3 scripts/verify.py --emmc "${install[0]}" --sysupgrade "${upgrade[0]}" \
    --overlay "$tmp/files" --loader-dir "$ib/target/linux/rockchip/image/ophub" --rootfs-mib "$ROOTFS_PARTSIZE"
# Read metadata without -t, which would strip it from the upgrade package.
"$ib/staging_dir/host/bin/fwtool" -q -i "$tmp/metadata.json" "${upgrade[0]}"
jq -e '.supported_devices == ["panther,x2"]' "$tmp/metadata.json" >/dev/null || {
    echo 'Invalid Panther X2 sysupgrade metadata' >&2
    exit 1
}

mkdir out
emmc="panther-x2-$tag-ext4-emmc.img"
sysupgrade="panther-x2-$tag-ext4-sysupgrade.tar"
cp "${install[0]}" "out/$emmc"
cp "${upgrade[0]}" "out/$sysupgrade"
cp "$manifest" out/manifest.txt
cp "$ib/.config" out/config.txt
cp "$ib/repositories" out/repositories
cp config/panther-x2.config out/packages.txt
cat config/versions.env "$ib/versions.env" > out/versions.env
cp LICENSE NOTICE out/
jq -n --arg project "$(git rev-parse HEAD 2>/dev/null || echo unknown)" \
    --arg upstream "$IMMORTAL_COMMIT" --arg immortal "$IMMORTAL_TAG" \
    --arg kernel "$KERNEL_VERSION" --arg tag "$tag" \
    --arg builder "$IB_TAG" --arg openclash "$openclash" --arg mihomo "$MIHOMO_VER" \
    --argjson rootfs_mib "$ROOTFS_PARTSIZE" --arg ip "$LAN_IP" --arg gw "$LAN_GW" --arg built "$(date -u +%FT%TZ)" \
    '{project:$project, upstream:$upstream, immortal_tag:$immortal, kernel:$kernel,
      tag:$tag, imagebuilder:$builder, openclash:$openclash, mihomo:$mihomo,
      rootfs_mib:$rootfs_mib, lan_ip:$ip, gateway:$gw, built_at:$built}' > out/build-info.json
(
    cd out
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$emmc" "$sysupgrade" > sha256sums.txt
    else
        shasum -a 256 "$emmc" "$sysupgrade" > sha256sums.txt
    fi
    sha256_check < sha256sums.txt
)
