"""Check resolved ImageBuilder packages and the actual rootfs overlay."""
import sys
import tarfile
from pathlib import Path


def check_packages(manifest, selection):
    installed = {line.split()[0] for line in manifest.splitlines() if line.strip()}
    wanted = set(selection.split())
    excluded = {pkg[1:] for pkg in wanted if pkg.startswith('-')}
    required = {pkg for pkg in wanted if not pkg.startswith('-')}
    excluded.update({'frpc', 'frps', 'ttyd', 'luci-theme-material', 'miniupnpd-nftables'})
    excluded.update('luci-app-' + name for name in
                    ('amlogic', 'ttyd', 'frpc', 'frps', 'samba4', 'upnp', 'ddns', 'diskman'))
    missing = required - installed
    extra = excluded & installed
    if missing or extra:
        raise ValueError(f'Missing packages: {sorted(missing)}, unwanted: {sorted(extra)}')


def check_overlay(rootfs, overlay):
    with tarfile.open(rootfs, 'r:gz') as tar:
        entries = {m.name.removeprefix('./'): m for m in tar}
        for source in overlay.rglob('*'):
            if not source.is_file():
                continue
            name = source.relative_to(overlay).as_posix()
            member = entries.get(name)
            if not member or not member.isfile() or tar.extractfile(member).read() != source.read_bytes():
                raise ValueError(f'Missing or changed overlay file: {name}')
            if source.stat().st_mode & 0o111 and not member.mode & 0o111:
                raise ValueError(f'Not executable: {name}')


if __name__ == '__main__':
    manifest, rootfs, overlay = map(Path, sys.argv[1:])
    check_packages(manifest.read_text(), Path('config/packages.txt').read_text())
    check_overlay(rootfs, overlay)
