#!/usr/bin/env bash
# Only work on disposable files. No system disks or loop devices are opened.
set -euo pipefail
. config/versions.env
test -f "$1"
test ! -e "out/panther-x2-$IMMORTAL_TAG-tf.img.gz"
echo "$DONOR_SHA256  work/donor.img.gz" | sha256sum -c -
stage=$(mktemp -d "$PWD/work/pack.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
root=$stage/root
mkdir "$root" "$stage/donor"
gzip -dc work/donor.img.gz > "$stage/base.img"
python3 scripts/image.py "$stage/base.img"
dd if="$stage/base.img" of="$stage/old.btrfs" bs=1M skip=400 count=1535 status=none
# Extract only the kernel module tree, including ophub's flat .ko symlinks.
btrfs restore -S --path-regex '^/(|usr(|/lib(|/modules(|/.*)))|lib(|/modules(|/.*)))$' \
    "$stage/old.btrfs" "$stage/donor"
modules=$(find "$stage/donor" -type d -path "*/lib/modules/$KERNEL" -print -quit)
test -n "$modules"
tar --numeric-owner -xzf "$1" -C "$root"
test -d "$root/lib/modules"
rm -rf -- "$root"/lib/modules/*
cp -a "$modules" "$root/lib/modules/"
cd "$root"
mkdir -p boot run
for mod in tun nft_tproxy nft_socket tcp_bbr nf_tables nf_tproxy_ipv4 nf_tproxy_ipv6; do
    test -s "lib/modules/$KERNEL/$mod.ko" || { echo "Missing $mod.ko"; exit 1; }
done
test -x etc/openclash/core/clash_meta
test -s etc/uci-defaults/zz-panther-init
grep -Fi immortalwrt etc/openwrt_release
grep -F 'uci -q set openclash.config.enable=1' usr/share/openclash/openclash.sh
# Keep the hardware module set fixed. Generic armsr sysupgrade images lack this boot chain.
mv sbin/sysupgrade sbin/sysupgrade-stock
cat > sbin/sysupgrade <<'EOF'
#!/bin/sh
case "$1" in
    -b|--create-backup|-l|--list-backup|-r|--restore-backup)
        exec /sbin/sysupgrade-stock "$@" ;;
esac
echo "Use a Panther X2 TF image for upgrades." >&2
exit 1
EOF
chmod 755 sbin/sysupgrade
printf 'UUID=%s / btrfs defaults,compress=zstd:6 0 0\n' "$2" > etc/fstab
cd - >/dev/null
truncate -s 1535M "$stage/new.btrfs"
mkfs.btrfs -q -m single -U "$2" -L PANTHER_TF -r "$root" "$stage/new.btrfs"
btrfs check --readonly "$stage/new.btrfs"
python3 scripts/image.py "$stage/base.img" --assemble "$stage/new.btrfs" "$stage/tf.img"
gzip -n -1 -c "$stage/tf.img" > "$stage/tf.img.gz"
gzip -t "$stage/tf.img.gz"
mv "$stage/tf.img.gz" "out/panther-x2-$IMMORTAL_TAG-tf.img.gz"
