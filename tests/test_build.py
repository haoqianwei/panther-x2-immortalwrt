import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts import image
from scripts.configure import configure


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = Path(tmp.name)

    def test_lan(self):
        configure(self.tree, '192.168.31.3', '192.168.31.1')
        init = (self.tree / 'files/etc/uci-defaults/zz-panther-init').read_text()
        for key in ('ipaddr=192.168.31.3', 'gateway=192.168.31.1', 'dhcp.lan.ignore=1',
                    'flow_offloading=0', 'masq=1'):
            self.assertIn(key, init)
        self.assertNotIn('__LAN_', init)

    def test_invalid_lan(self):
        for ip in ('192.168.1.1', '192.168.1.255', '192.168.2.3', 'bad'):
            with self.assertRaises(ValueError):
                configure(self.tree, ip, '192.168.1.1')

    def test_assembly(self):
        # Reduce sparse disk sizes for CI while preserving GPT and superblock offsets.
        start = 17 << 20
        end = start + (1 << 20)
        size = end + 4096
        with patch.multiple(image, ROOT=start, END=end, SIZE=size):
            self.exercise_image(start, end, size)

    def exercise_image(self, start, end, size):
        donor, root, result = [self.tree / s for s in ('base', 'root', 'image')]
        old, new = uuid.uuid4(), uuid.uuid4()
        def superblock(f, offset, fsid):
            f.seek(offset + 65536 + 32)
            f.write(fsid.bytes + bytes(16) + b'_BHRfS_M')
        with donor.open('wb') as f:
            for off in (512, size-512):
                f.seek(off)
                f.write(b'EFI PART')
            f.seek(1056)
            f.write(image.struct.pack('<QQ', 32768, 817151))
            f.seek(1184)
            f.write(image.struct.pack('<QQ', 819200, 3962879))
            f.seek(16 << 20)
            f.write(image.ENV + str(old).encode() + b'\nrootfstype=btrfs\n')
            f.seek(start)
            f.write(b'old-root')
            superblock(f, start, old)
            f.truncate(size)
        with root.open('wb') as f:
            superblock(f, 0, new)
            f.truncate(end-start)
        image.assemble(donor, root, result)
        self.assertEqual(image.inspect(result)[0], new)
        self.assertEqual(image.inspect(donor)[0], old)
        with result.open('rb') as f:
            f.seek(start)
            self.assertEqual(f.read(end-start), root.read_bytes())
        with self.assertRaises(FileExistsError):
            image.assemble(donor, root, result)
        with donor.open('r+b') as f:
            f.seek(16 << 20)
            f.write(b'wrong board')
        with self.assertRaises(ValueError):
            image.inspect(donor)
