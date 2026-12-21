import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.verify import check_overlay, check_packages


class ImageBuilderTests(TestCase):
    def test_package_selection(self):
        selection = Path('config/packages.txt').read_text()
        manifest = ''.join(f'{p} - 1\n' for p in selection.split() if not p.startswith('-'))
        check_packages(manifest, selection)
        for bad in (manifest.replace('luci-app-openclash ', 'other '),
                    manifest + 'automount - 1\n', manifest + 'luci-app-frpc - 1\n'):
            with self.assertRaises(ValueError):
                check_packages(bad, selection)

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
            script.write_text('exit 1')
            with self.assertRaisesRegex(ValueError, 'changed'):
                check_overlay(archive, overlay)
