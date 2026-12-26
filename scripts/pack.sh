#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Only work on disposable files. No system disks or loop devices are opened.
set -euo pipefail
. config/versions.env
test -f "$1"
tag=$(python3 -c 'import json; print(json.load(open("out/build-info.json"))["tag"])')
output="panther-x2-$tag-tf.img.gz"
[[ ! -e "out/$output" ]] || { echo "Refusing to overwrite out/$output" >&2; exit 1; }
echo "$DONOR_SHA256  work/donor.img.gz" | sha256sum -c -
stage=$(mktemp -d "$PWD/work/pack.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
root=$stage/root
mkdir "$root"
gzip -dc work/donor.img.gz > "$stage/base.img"
tar --numeric-owner -xzf "$1" -C "$root"
test -d "$root/lib/modules"
rm -rf -- "$root"/lib/modules/*
modules="$root/lib/modules/$KERNEL"
mkdir "$modules"
work/module-reader/bin/python scripts/modules.py "$stage/base.img" "$KERNEL" | tar -xf - -C "$modules"
test -z "$(find "$modules" -xtype l -print -quit)"
python3 -c 'import sys; from scripts.verify import check_aarch64_elf; check_aarch64_elf(sys.argv[1])' \
    "$root/etc/openclash/core/clash_meta"
cd "$root"
mkdir -p boot run
for mod in tun nft_tproxy nft_socket tcp_bbr nf_tables nf_tproxy_ipv4 nf_tproxy_ipv6; do
    test -s "lib/modules/$KERNEL/$mod.ko" || { echo "Missing $mod.ko" >&2; exit 1; }
done
for tool in etc/openclash/core/clash_meta etc/openclash/custom/openclash_custom_overwrite.sh usr/libexec/platform/packet-steering.sh; do
    test -x "$tool" || { echo "Not executable: $tool" >&2; exit 1; }
done
for cfg in etc/uci-defaults/zz-panther-init etc/uci-defaults/zz-panther-openclash etc/sysctl.d/99-panther.conf usr/share/openclash/openclash.sh; do
    test -s "$cfg" || { echo "Missing $cfg" >&2; exit 1; }
done
if grep -q '__LAN_' etc/uci-defaults/zz-panther-init; then
    echo 'Unreplaced LAN placeholder in zz-panther-init' >&2
    exit 1
fi
grep -Fi immortalwrt etc/openwrt_release
# Keep the hardware module set fixed. Generic armsr sysupgrade images lack this boot chain.
mv sbin/sysupgrade sbin/sysupgrade-stock
cat > sbin/sysupgrade <<'EOF'
#!/bin/sh
for arg in "$@"; do
    case "$arg" in
        -b|--create-backup|-l|--list-backup|-r|--restore-backup)
            exec /sbin/sysupgrade-stock "$@" ;;
    esac
done
echo "Use a Panther X2 TF image for upgrades." >&2
exit 1
EOF
chmod 755 sbin/sysupgrade
printf 'UUID=%s / btrfs defaults,compress=zstd:6 0 0\n' "$2" > etc/fstab
cd - >/dev/null
root_size=$(python3 -c 'from scripts.image import END, ROOT; print(END - ROOT)')
truncate -s "$root_size" "$stage/new.btrfs"
mkfs.btrfs -q -m single -U "$2" -L PANTHER_TF -r "$root" "$stage/new.btrfs"
btrfs check --readonly "$stage/new.btrfs"
python3 scripts/image.py "$stage/base.img" --assemble "$stage/new.btrfs" "$stage/tf.img"
gzip -n -1 -c "$stage/tf.img" > "$stage/tf.img.gz"
gzip -t "$stage/tf.img.gz"
mv "$stage/tf.img.gz" "out/$output"
(cd out && sha256sum "$output" > sha256sums.txt && sha256sum -c sha256sums.txt)
