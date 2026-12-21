#!/usr/bin/env bash
set -euo pipefail
. config/versions.env
LAN_IP=${LAN_IP:-192.168.1.250}
LAN_GW=${LAN_GW:-192.168.1.1}
mkdir -p work
fetch() {
    if [[ ! -f $2 ]]; then
        curl -fsSL --retry 3 "$1" -o "$2.part"
        mv "$2.part" "$2"
    fi
    echo "$3  $2" | shasum -a 256 -c -
}
mode=${1:-all}
case "$mode" in
    fetch|all|rootfs|pack) ;;
    *) echo 'Usage: build.sh [fetch|all|rootfs|pack]' >&2; exit 2 ;;
esac
pack() {
    fetch "$DONOR_URL" work/donor.img.gz "$DONOR_SHA256"
    (cd work && sha256sum -c rootfs.sha256)
    python3 -m venv work/module-reader
    work/module-reader/bin/pip install --disable-pip-version-check -r config/requirements.txt
    fakeroot bash scripts/pack.sh work/rootfs.tar.gz "$(cat /proc/sys/kernel/random/uuid)"
    (cd out && sha256sum ./*.img.gz > sha256sums.txt && sha256sum -c sha256sums.txt)
}
if [[ $mode == pack ]]; then
    test -s out/manifest.txt
    pack
    exit 0
fi
version=${IMMORTAL_TAG#v}
archive="immortalwrt-imagebuilder-$version-armsr-armv8.Linux-x86_64.tar.zst"
fetch "https://downloads.immortalwrt.org/releases/$version/targets/armsr/armv8/$archive" work/ib.tar.zst "$IMAGEBUILDER_SHA256"
fetch "https://github.com/MetaCubeX/mihomo/releases/download/$MIHOMO_VER/mihomo-linux-arm64-$MIHOMO_VER.gz" work/mihomo.gz "$MIHOMO_SHA256"
if [[ $mode == fetch ]]; then
    fetch "$DONOR_URL" work/donor.img.gz "$DONOR_SHA256"
    exit 0
fi
[[ $(uname -sm) == "Linux x86_64" && $EUID != 0 ]] || { echo 'Run on Linux x86_64 as a non-root user.'; exit 1; }
[[ ! -e out ]] || { echo 'Move the existing out/ before rebuilding.' >&2; exit 1; }
ib=$(mktemp -d "$PWD/work/imagebuilder.XXXXXXXX")
trap 'rm -rf -- "$ib"' EXIT
python3 scripts/configure.py "$ib" "$LAN_IP" "$LAN_GW"
tar --zstd -xf work/ib.tar.zst --strip-components=1 -C "$ib"
grep -Fxq CONFIG_TARGET_ROOTFS_TARGZ=y "$ib/.config"
# Only the tar rootfs is consumed by the RK3566 packer.
sed -i -E '/^CONFIG_(TARGET_ROOTFS_(EXT4FS|SQUASHFS|CPIOGZ|INITRAMFS)|QCOW2_IMAGES|VMDK_IMAGES)=y$/d' "$ib/.config"
core="$ib/files/etc/openclash/core"
mkdir -p "$core"
gzip -dc work/mihomo.gz > "$core/clash_meta"
chmod 755 "$core/clash_meta"

packages=$(paste -sd ' ' config/packages.txt)
make -C "$ib" image PROFILE=generic PACKAGES="$packages" FILES="$ib/files"
bin="$ib/bin/targets/armsr/armv8"
shopt -s nullglob
roots=("$bin"/*-generic-targz-rootfs.tar.gz)
if (( ${#roots[@]} == 0 )); then roots=("$bin"/*-armv8-rootfs.tar.gz); fi
manifests=("$bin"/*.manifest)
[[ ${#roots[@]} == 1 && ${#manifests[@]} == 1 ]] || { ls -l "$bin"; exit 1; }
python3 scripts/verify.py "${manifests[0]}" "${roots[0]}" "$ib/files"
cp "${roots[0]}" work/rootfs.tar.gz
(cd work && sha256sum rootfs.tar.gz > rootfs.sha256)
mkdir out
cp "${manifests[0]}" out/manifest.txt
cp config/versions.env config/packages.txt "$ib/repositories" LICENSE NOTICE out/
printf 'LAN_IP=%s\nLAN_GW=%s\n' "$LAN_IP" "$LAN_GW" > out/network.txt
if [[ $mode == all ]]; then pack; fi
