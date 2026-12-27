#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -eu
sudo apt-get update
sudo apt-get install -y --no-install-recommends build-essential gawk gettext \
    libncurses-dev libssl-dev git python3 python3-setuptools rsync unzip file \
    wget curl jq zstd perl util-linux e2fsprogs dosfstools mtools u-boot-tools \
    zlib1g-dev time xz-utils
