"""Check resolved ImageBuilder packages and the actual rootfs overlay."""
import argparse
import struct
import tarfile
from pathlib import Path

EM_AARCH64 = 183


def parse_manifest(manifest):
    installed = {}
    for line in manifest.splitlines():
        parts = line.split()
        if not parts:
            continue
        installed[parts[0]] = parts[-1] if len(parts) >= 3 and parts[1] == '-' else ''
    return installed


def check_packages(manifest, selection, openclash_tag=None):
    installed = parse_manifest(manifest)
    wanted = {token for line in selection.splitlines()
              if (token := line.strip()) and not token.startswith('#')}
    excluded = {pkg[1:] for pkg in wanted if pkg.startswith('-')}
    required = {pkg for pkg in wanted if not pkg.startswith('-')}
    excluded.update({'frpc', 'frps', 'ttyd', 'luci-theme-material', 'miniupnpd-nftables'})
    excluded.update('luci-app-' + name for name in
                    ('amlogic', 'ttyd', 'frpc', 'frps', 'samba4', 'upnp', 'ddns', 'diskman'))
    missing = required - installed.keys()
    extra = excluded & installed.keys()
    if missing or extra:
        raise ValueError(f'Missing packages: {sorted(missing)}, unwanted: {sorted(extra)}')
    if openclash_tag:
        expected = openclash_tag.removeprefix('v')
        actual = installed.get('luci-app-openclash', '')
        if actual.split('-', 1)[0] != expected:
            raise ValueError(f'Expected OpenClash {openclash_tag}, found {actual!r}')


def check_aarch64_elf(path):
    with Path(path).open('rb') as f:
        header = f.read(20)
    if len(header) < 20:
        raise ValueError(f'Truncated binary: {path}')
    magic, elf_class, data_encoding, machine = struct.unpack('<4sBB12xH', header)
    if magic != b'\x7fELF' or elf_class != 2 or data_encoding != 1 or machine != EM_AARCH64:
        raise ValueError(f'Expected 64-bit little-endian AArch64 ELF: {path}')


def check_overlay(rootfs, overlay):
    expected = {p.relative_to(overlay).as_posix(): p for p in overlay.rglob('*') if p.is_file()}
    seen = set()
    with tarfile.open(rootfs, 'r|gz') as tar:
        for member in tar:
            name = member.name.removeprefix('./')
            if name not in expected:
                continue
            source = expected[name]
            if name in seen or not member.isfile():
                raise ValueError(f'Invalid or duplicate overlay file: {name}')
            if source.stat().st_mode & 0o111 and not member.mode & 0o111:
                raise ValueError(f'Not executable: {name}')
            with source.open('rb') as local, tar.extractfile(member) as packed:
                while True:
                    chunk = local.read(1024 * 1024)
                    if chunk != packed.read(1024 * 1024):
                        raise ValueError(f'Content changed for overlay file: {name}')
                    if not chunk:
                        break
            seen.add(name)
    if missing := expected.keys() - seen:
        raise ValueError(f'Missing overlay files: {sorted(missing)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('rootfs', nargs='?', type=Path)
    parser.add_argument('overlay', nargs='?', type=Path)
    parser.add_argument('--packages', type=Path, default=Path('config/packages.txt'))
    parser.add_argument('--openclash-tag')
    parser.add_argument('--manifest-only', action='store_true')
    args = parser.parse_args()
    check_packages(args.manifest.read_text(), args.packages.read_text(), args.openclash_tag)
    if not args.manifest_only:
        if not args.rootfs or not args.overlay:
            parser.error('rootfs and overlay are required unless --manifest-only is set')
        check_overlay(args.rootfs, args.overlay)
