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
    fetch|all|compile|pack) ;;
    *) echo 'Usage: build.sh [fetch|all|compile|pack]' >&2; exit 2 ;;
esac
pack() {
    fetch "$DONOR_URL" work/donor.img.gz "$DONOR_SHA256"
    (cd work && sha256sum -c rootfs.sha256)
    fakeroot bash scripts/pack.sh work/rootfs.tar.gz "$(cat /proc/sys/kernel/random/uuid)"
    (cd out && sha256sum ./*.img.gz > sha256sums.txt && sha256sum -c sha256sums.txt)
}
if [[ $mode == pack ]]; then
    test -s out/manifest.txt
    pack
    exit 0
fi
fetch "https://github.com/MetaCubeX/mihomo/releases/download/$MIHOMO_VER/mihomo-linux-arm64-$MIHOMO_VER.gz" work/mihomo.gz "$MIHOMO_SHA256"
if [[ $mode == fetch ]]; then
    fetch "$DONOR_URL" work/donor.img.gz "$DONOR_SHA256"
    exit 0
fi
[[ $(uname -s) == Linux && $EUID != 0 ]] || { echo 'Run on Linux as a non-root user.'; exit 1; }
[[ ! -e out ]] || { echo 'Move the existing out/ before rebuilding.' >&2; exit 1; }
if [[ ! -d openwrt ]]; then
    git clone --depth 1 --branch "$IMMORTAL_TAG" https://github.com/immortalwrt/immortalwrt.git openwrt
fi
[[ $(git -C openwrt rev-parse HEAD) == "$IMMORTAL_COMMIT" ]]
python3 scripts/configure.py openwrt "$LAN_IP" "$LAN_GW"
core=openwrt/files/etc/openclash/core
mkdir -p "$core"
gzip -dc work/mihomo.gz > "$core/clash_meta"
chmod 755 "$core/clash_meta"
(
    cd openwrt
    ./scripts/feeds update -a
    # A reused feed must not carry local changes from an earlier build.
    git -C feeds/luci diff --exit-code HEAD -- applications/luci-app-openclash/root/usr/share/openclash/openclash.sh
    ./scripts/feeds install -a
    cp ../config/panther.config .config
    make defconfig
    for key in TARGET_armsr_armv8_DEVICE_generic TARGET_ROOTFS_TARGZ PACKAGE_luci-app-openclash \
        PACKAGE_dnsmasq-full PACKAGE_kmod-tun PACKAGE_kmod-nft-tproxy PACKAGE_kmod-nft-socket; do
        grep -Fx "CONFIG_$key=y" .config
    done
    grep -Fx 'CONFIG_AUTOREMOVE=y' .config
    df -h . /tmp
    make download -j"$(nproc)"
    make -j"$(nproc)" || make -j1 V=s
)
bin=openwrt/bin/targets/armsr/armv8
mkdir out
cp "$bin"/*.manifest out/manifest.txt
if grep -E '^(automount|luci-app-(amlogic|attendedsysupgrade|ttyd|frpc|frps|samba4|upnp|ddns|diskman)|luci-theme-material|frpc|frps|ttyd|miniupnpd[^ ]*) ' out/manifest.txt; then
    echo 'Unexpected package in manifest' >&2
    exit 1
fi
grep '^luci-app-openclash ' out/manifest.txt
cp openwrt/.config out/config.txt
cp config/versions.env openwrt/feeds.conf.default LICENSE NOTICE out/
printf 'LAN_IP=%s\nLAN_GW=%s\n' "$LAN_IP" "$LAN_GW" > out/network.txt
shopt -s nullglob
roots=("$bin"/*-generic-targz-rootfs.tar.gz)
if (( ${#roots[@]} == 0 )); then roots=("$bin"/*-armv8-rootfs.tar.gz); fi
test "${#roots[@]}" = 1
cp "${roots[0]}" work/rootfs.tar.gz
(cd work && sha256sum rootfs.tar.gz > rootfs.sha256)
if [[ $mode == all ]]; then pack; fi
