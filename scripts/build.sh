#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
. config/versions.env
LAN_IP=${LAN_IP:-192.168.1.250}
LAN_GW=${LAN_GW:-192.168.1.1}
mkdir -p work

sha256_check() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum -c -
    else
        shasum -a 256 -c -
    fi
}

download() {
    if [[ ! -f $2 ]]; then
        curl -fsSL --retry 3 "$1" -o "$2.part"
        mv "$2.part" "$2"
    fi
}

fetch() {
    download "$1" "$2"
    echo "$3  $2" | sha256_check
}

mode=${1:-all}
case "$mode" in
    fetch|all|rootfs|pack|--check-packages) ;;
    *) echo 'Usage: build.sh [fetch|all|rootfs|pack|--check-packages]' >&2; exit 2 ;;
esac

if [[ ! ${OPENCLASH_TAG:-} =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ||
      ! ${OPENCLASH_SHA256:-} =~ ^[0-9a-f]{64}$ ]]; then
    echo 'Set OPENCLASH_TAG and OPENCLASH_SHA256 in config/versions.env.' >&2
    exit 1
fi

rootfs_checksums() {
    sha256sum work/rootfs.tar.gz out/{versions.env,packages.txt,network.txt,manifest.txt,repositories,build-info.json}
}

ensure_module_reader() {
    local stamp="work/module-reader/.requirements.sha256"
    local wanted
    wanted=$(sha256sum config/requirements.txt)
    if [[ ! -x work/module-reader/bin/python || ! -f $stamp || $(<"$stamp") != "$wanted" ]]; then
        rm -rf work/module-reader
        python3 -m venv work/module-reader
        work/module-reader/bin/pip install --disable-pip-version-check --require-hashes -r config/requirements.txt
        printf '%s\n' "$wanted" > "$stamp"
    fi
}

pack() {
    test -s out/manifest.txt || { echo "Missing or empty out/manifest.txt" >&2; exit 1; }
    test -s out/build-info.json || { echo "Missing or empty out/build-info.json" >&2; exit 1; }
    cmp config/versions.env out/versions.env
    cmp config/packages.txt out/packages.txt
    rootfs_checksums | diff -u work/rootfs.sha256 -
    download "$DONOR_URL" work/donor.img.gz
    ensure_module_reader
    fakeroot bash scripts/pack.sh work/rootfs.tar.gz "$(cat /proc/sys/kernel/random/uuid)"
}

if [[ $mode == pack ]]; then
    pack
    exit 0
fi

version=${IMMORTAL_TAG#v}
archive="immortalwrt-imagebuilder-$version-armsr-armv8.Linux-x86_64.tar.zst"
openclash_apk="luci-app-openclash-${OPENCLASH_TAG#v}.apk"
fetch "https://downloads.immortalwrt.org/releases/$version/targets/armsr/armv8/$archive" work/ib.tar.zst "$IMAGEBUILDER_SHA256"
fetch "https://github.com/vernesong/OpenClash/releases/download/$OPENCLASH_TAG/$openclash_apk" "work/$openclash_apk" "$OPENCLASH_SHA256"

if [[ $mode != --check-packages ]]; then
    fetch "https://github.com/MetaCubeX/mihomo/releases/download/$MIHOMO_VER/mihomo-linux-arm64-$MIHOMO_VER.gz" work/mihomo.gz "$MIHOMO_SHA256"
fi
if [[ $mode == fetch ]]; then
    fetch "$DONOR_URL" work/donor.img.gz "$DONOR_SHA256"
    exit 0
fi

[[ $(uname -sm) == "Linux x86_64" && $EUID != 0 ]] || { echo 'Run on Linux x86_64 as a non-root user.' >&2; exit 1; }
if [[ $mode != --check-packages && -e out ]]; then
    echo 'Move the existing out/ before rebuilding.' >&2
    exit 1
fi

ib=$(mktemp -d "$PWD/work/imagebuilder.XXXXXXXX")
trap 'rm -rf -- "$ib"' EXIT
zstd -dc work/ib.tar.zst | tar -xf - --strip-components=1 -C "$ib"
for key in USE_APK SIGNATURE_CHECK TARGET_ROOTFS_TARGZ; do
    grep -Fxq "CONFIG_$key=y" "$ib/.config" || { echo "Incompatible ImageBuilder: $key" >&2; exit 1; }
done
grep -q '/luci/packages.adb$' "$ib/repositories" || { echo 'Missing APK repositories' >&2; exit 1; }

# Sign a copy of the checksum-verified APK with this build's temporary key so
# work/<apk> stays unmodified and LuCI feed cannot shadow the pinned version.
cp "work/$openclash_apk" "$ib/$openclash_apk"
make -C "$ib" _check_keys
"$ib/staging_dir/host/bin/apk" adbsign --allow-untrusted --sign "$ib/keys/local-private-key.pem" "$ib/$openclash_apk"

packages=$(awk -v file="$ib/$openclash_apk" 'NF && $1 !~ /^#/ {print ($1 == "luci-app-openclash" ? file : $1)}' \
    config/packages.txt | paste -sd ' ' -)

target=image
args=(PROFILE=generic PACKAGES="$packages")
if [[ $mode == --check-packages ]]; then
    target=manifest
else
    # Only the tar rootfs is consumed by the RK3566 packer.
    grep -Ev '^CONFIG_(TARGET_ROOTFS_(EXT4FS|SQUASHFS|CPIOGZ|INITRAMFS)|QCOW2_IMAGES|VMDK_IMAGES)=y$' "$ib/.config" > "$ib/.config.tmp"
    mv "$ib/.config.tmp" "$ib/.config"
    python3 scripts/configure.py "$ib" "$LAN_IP" "$LAN_GW"
    core="$ib/files/etc/openclash/core"
    mkdir -p "$core"
    gzip -dc work/mihomo.gz > "$core/clash_meta"
    chmod 755 "$core/clash_meta"
    python3 -c 'import sys; from scripts.verify import check_aarch64_elf; check_aarch64_elf(sys.argv[1])' "$core/clash_meta"
    args+=(FILES="$ib/files")
fi

make -C "$ib" "$target" "${args[@]}" 2>&1 | tee "$ib/build.log"
if grep -E '(^|[[:space:]])ERROR:' "$ib/build.log"; then exit 1; fi

if [[ $mode == --check-packages ]]; then
    grep -E '^[^ ]+ - [^ ]+$' "$ib/build.log" > "$ib/manifest.txt"
    python3 scripts/verify.py --manifest-only --openclash-tag "$OPENCLASH_TAG" "$ib/manifest.txt"
    exit 0
fi

bin="$ib/bin/targets/armsr/armv8"
shopt -s nullglob
roots=("$bin"/*-generic-targz-rootfs.tar.gz)
if (( ${#roots[@]} == 0 )); then roots=("$bin"/*-armv8-rootfs.tar.gz); fi
manifests=("$bin"/*.manifest)
[[ ${#roots[@]} == 1 && ${#manifests[@]} == 1 ]] || { ls -l "$bin"; exit 1; }
python3 scripts/verify.py --openclash-tag "$OPENCLASH_TAG" "${manifests[0]}" "${roots[0]}" "$ib/files"

tag="$IMMORTAL_TAG-${REVISION:-local}"
openclash=$(awk '$1=="luci-app-openclash"{print $NF}' "${manifests[0]}")
project=$(git rev-parse HEAD 2>/dev/null || echo unknown)

cp "${roots[0]}" work/rootfs.tar.gz
mkdir out
cp "${manifests[0]}" out/manifest.txt
cp config/versions.env config/packages.txt "$ib/repositories" LICENSE NOTICE out/
printf 'LAN_IP=%s\nLAN_GW=%s\n' "$LAN_IP" "$LAN_GW" > out/network.txt
jq -n --arg project "$project" --arg immortal "$IMMORTAL_TAG" --arg tag "$tag" \
    --arg kernel "$KERNEL" --arg openclash "$openclash" --arg mihomo "$MIHOMO_VER" \
    --arg ip "$LAN_IP" --arg gw "$LAN_GW" --arg built "$(date -u +%FT%TZ)" \
    '{project:$project, immortal_tag:$immortal, tag:$tag, kernel:$kernel,
      openclash:$openclash, mihomo:$mihomo, lan_ip:$ip, gateway:$gw, built_at:$built}' \
    > out/build-info.json
rootfs_checksums > work/rootfs.sha256
if [[ $mode == all ]]; then pack; fi
