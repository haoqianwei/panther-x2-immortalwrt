#!/usr/bin/env bash
set -eu
sudo apt-get update
sudo apt-get install -y --no-install-recommends build-essential libncurses-dev libssl-dev \
    python3 python3-setuptools python3-pyelftools python3-pycryptodome python3-requests \
    rsync unzip zlib1g-dev file wget curl time gawk gettext git jq perl libdigest-sha-perl \
    python3-venv btrfs-progs fakeroot util-linux xz-utils zstd
