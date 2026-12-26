import gzip
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.verify import EM_AARCH64, check_aarch64_elf, check_overlay, check_packages


def make_elf(elf_class=2, data_encoding=1, machine=EM_AARCH64):
    return struct.pack('<4sBB12xH', b'\x7fELF', elf_class, data_encoding, machine) + b'\x00' * 44


class ImageBuilderTests(TestCase):
    def test_package_selection(self):
        selection = '# comment\n' + Path('config/packages.txt').read_text()
        manifest = ''.join(f'{p} - 1\n' for p in selection.split()
                           if not p.startswith(('-', '#')) and p != 'comment')
        check_packages(manifest, selection)
        check_packages(manifest.replace('luci-app-openclash - 1', 'luci-app-openclash - 0.48.002-r1'),
                       selection, openclash_tag='v0.48.002')
        check_packages(manifest.replace('luci-app-openclash - 1', 'luci-app-openclash - 0.48.002'),
                       selection, openclash_tag='v0.48.002')
        with self.assertRaisesRegex(ValueError, 'Expected OpenClash'):
            check_packages(manifest.replace('luci-app-openclash - 1', 'luci-app-openclash - 0.47.156'),
                           selection, openclash_tag='v0.48.002')
        for bad in (manifest.replace('luci-app-openclash ', 'other '),
                    manifest + 'automount - 1\n', manifest + 'luci-app-frpc - 1\n'):
            with self.assertRaises(ValueError):
                check_packages(bad, selection)

    def test_check_aarch64_elf(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            valid = base / 'clash_meta'
            valid.write_bytes(make_elf())
            check_aarch64_elf(valid)

            for name, payload in (
                ('x86_64', make_elf(machine=62)),
                ('arm32', make_elf(elf_class=1, machine=40)),
                ('big_endian', make_elf(data_encoding=2)),
                ('not_elf', b'#!/bin/sh\nexit 0\n' + b'0' * 32),
                ('truncated', b'\x7fELF'),
            ):
                bad = base / name
                bad.write_bytes(payload)
                with self.assertRaises(ValueError):
                    check_aarch64_elf(bad)

    def test_overlay(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            overlay = base / 'files'
            overlay.mkdir()
            script = overlay / 'init'
            script.write_text('exit 0')
            script.chmod(0o644)
            archive = base / 'root.tar.gz'
            with tarfile.open(archive, 'w:gz') as tar:
                tar.add(overlay, arcname='.')
            check_overlay(archive, overlay)
            script.chmod(0o755)
            with self.assertRaisesRegex(ValueError, 'Not executable'):
                check_overlay(archive, overlay)
            script.chmod(0o644)
            script.write_text('exit 1')
            with self.assertRaisesRegex(ValueError, 'changed'):
                check_overlay(archive, overlay)

            script.write_text('exit 0')
            (overlay / 'extra').touch()
            with self.assertRaisesRegex(ValueError, 'Missing'):
                check_overlay(archive, overlay)

    def test_build_script_rootfs_and_check_packages(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('files', 'LICENSE', 'NOTICE'):
                (root / name).symlink_to(Path(name).resolve())
            shutil.copytree('config', root / 'config')
            shutil.copytree('scripts', root / 'scripts')
            tools = root / 'bin'
            tools.mkdir()

            ib = root / 'builder'
            ib.mkdir()
            (ib / '.config').write_text(
                'CONFIG_USE_APK=y\nCONFIG_SIGNATURE_CHECK=y\nCONFIG_TARGET_ROOTFS_TARGZ=y\n'
                'CONFIG_TARGET_ROOTFS_EXT4FS=y\n'
            )
            (ib / 'repositories').write_text('https://example.invalid/luci/packages.adb\n')
            apk_bin = ib / 'staging_dir/host/bin/apk'
            apk_bin.parent.mkdir(parents=True)
            apk_bin.write_text("""#!/bin/sh -e
test "$1" = adbsign
test "$3" = --sign
test -s "$4"
grep -qx 'test apk' "$5"
echo signed > "$5"
""")
            apk_bin.chmod(0o755)
            (ib / 'Makefile').write_text("""
_check_keys:
\t@mkdir -p keys
\t@echo key > keys/local-private-key.pem
image manifest:
\t@test "$(PROFILE)" = generic
\t@echo "$(MESSAGE)"
\t@grep -qx signed "$(filter %.apk,$(PACKAGES))"
\t@test -z "$(filter luci-app-openclash,$(PACKAGES))"
\t@for pkg in $(filter-out -% %.apk,$(PACKAGES)); do echo "$$pkg - 1"; done > test.manifest
\t@echo "luci-app-openclash - $$OC_VERSION" >> test.manifest
ifeq ($(MAKECMDGOALS),image)
\t@! grep -q '^CONFIG_TARGET_ROOTFS_EXT4FS=y$$' .config
\t@test -x "$(FILES)/etc/openclash/core/clash_meta"
\t@mkdir -p bin/targets/armsr/armv8
\t@cp test.manifest bin/targets/armsr/armv8/immortalwrt-armsr-armv8.manifest
\t@tar -czf bin/targets/armsr/armv8/immortalwrt-armsr-armv8-generic-targz-rootfs.tar.gz -C "$(FILES)" .
else
\t@test -z "$(FILES)"
\t@cat test.manifest
endif
""")
            archive = root / 'ib.tar'
            with tarfile.open(archive, 'w') as tar:
                tar.add(ib, arcname='builder')
            plugin = root / 'plugin.apk'
            plugin.write_bytes(b'test apk\n')
            core = root / 'mihomo.gz'
            core.write_bytes(gzip.compress(make_elf()))

            stubs = {
                'uname': 'echo "Linux x86_64"',
                'zstd': 'test "$1" = -dc; cat "$2"',
                'git': 'echo deadbeef',
                'jq': """python3 -c '
import json, sys
args = sys.argv[1:]
kv = {}
i = 0
while i < len(args):
    if args[i] == "--arg":
        kv[args[i+1]] = args[i+2]
        i += 3
    else:
        i += 1
print(json.dumps({
    "project": kv["project"], "immortal_tag": kv["immortal"], "tag": kv["tag"],
    "kernel": kv["kernel"], "openclash": kv["openclash"], "mihomo": kv["mihomo"],
    "lan_ip": kv["ip"], "gateway": kv["gw"], "built_at": kv["built"],
}))
' "$@" """,
                'curl': """
case "$4" in
    */immortalwrt-imagebuilder-*.tar.zst) cp ib.tar "$6" ;;
    */luci-app-openclash-*.apk) cp plugin.apk "$6" ;;
    */mihomo-linux-arm64-*.gz) cp mihomo.gz "$6" ;;
    *) exit 1 ;;
esac""",
            }
            for name, body in stubs.items():
                p = tools / name
                p.write_text('#!/bin/sh -e\n' + body + '\n')
                p.chmod(0o755)

            versions = root / 'config/versions.env'
            oc_ver = next(line.split('=v')[1] for line in versions.read_text().splitlines()
                          if line.startswith('OPENCLASH_TAG='))
            with versions.open('a') as f:
                f.write(f'\nIMAGEBUILDER_SHA256={hashlib.sha256(archive.read_bytes()).hexdigest()}\n')
                f.write(f'OPENCLASH_SHA256={hashlib.sha256(plugin.read_bytes()).hexdigest()}\n')
                f.write(f'MIHOMO_SHA256={hashlib.sha256(core.read_bytes()).hexdigest()}\n')

            def run(*args, message='ok', oc_version=oc_ver, revision='r7.1'):
                env = dict(os.environ, PATH=f'{tools}:{os.environ["PATH"]}',
                           MESSAGE=message, OC_VERSION=oc_version, REVISION=revision)
                return subprocess.run(['bash', 'scripts/build.sh', *args], cwd=root,
                                      env=env, capture_output=True, text=True)

            res = run('--check-packages')
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertFalse((root / 'out').exists())

            # Cached APK in work/ must remain unsigned so repeated runs pass SHA256.
            self.assertEqual((root / f'work/luci-app-openclash-{oc_ver}.apk').read_bytes(), b'test apk\n')

            bad_ver = run('--check-packages', oc_version='0.1.0')
            self.assertNotEqual(bad_ver.returncode, 0)
            self.assertIn('Expected OpenClash', bad_ver.stderr)

            bad_log = run('--check-packages', message='ERROR: broken index')
            self.assertNotEqual(bad_log.returncode, 0)

            res = run('rootfs')
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            info = json.loads((root / 'out/build-info.json').read_text())
            self.assertEqual(info['tag'], 'v25.12.2-r7.1')
            self.assertEqual(info['openclash'], oc_ver)
            self.assertEqual(info['project'], 'deadbeef')
            self.assertTrue((root / 'work/rootfs.sha256').is_file())
            self.assertIn('out/build-info.json', (root / 'work/rootfs.sha256').read_text())
