#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -eu

mode=${1:-all}
packages=(curl python3)
case "$mode" in
    all|rootfs|pack|check-packages) ;;
    *) echo 'Usage: dependencies.sh [all|rootfs|pack|check-packages]' >&2; exit 2 ;;
esac
if [[ $mode != pack ]]; then
    packages+=(build-essential libncurses-dev libssl-dev python3-setuptools python3-pyelftools
        python3-pycryptodome python3-requests rsync unzip zlib1g-dev file wget time gawk
        gettext git jq perl util-linux xz-utils zstd)
fi
if [[ $mode == all || $mode == pack ]]; then
    packages+=(python3-venv btrfs-progs fakeroot)
fi
sudo apt-get update
sudo apt-get install -y --no-install-recommends "${packages[@]}"
