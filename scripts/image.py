"""Inspect a pinned Panther GPT and assemble only regular files, never devices."""
import argparse
import mmap
import shutil
import struct
import uuid
from pathlib import Path

SECTOR = 512
BOOT = 32768 * SECTOR
BOOT_END = 817152 * SECTOR
ROOT = 819200 * SECTOR
END = 3962880 * SECTOR
SIZE = 3964928 * SECTOR
ENV = b'fdtfile=rockchip/rk3566-panther-x2.dtb\nrootdev=UUID='


def inspect(path):
    if not path.is_file() or path.stat().st_size != SIZE:
        raise ValueError('unexpected donor image size or type')
    with path.open('rb') as src, mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[512:520] != b'EFI PART' or data[-512:-504] != b'EFI PART':
            raise ValueError('missing GPT')
        for i, (start, end) in enumerate(((BOOT, BOOT_END), (ROOT, END))):
            extent = (start // SECTOR, end // SECTOR - 1)
            if struct.unpack_from('<QQ', data, 1024 + 128*i + 32) != extent:
                raise ValueError('unexpected partition layout')
        sb = ROOT + 65536
        if data[sb+64:sb+72] != b'_BHRfS_M':
            raise ValueError('not a Btrfs root')
        fsid = uuid.UUID(bytes=data[sb+32:sb+48])
        line = ENV + str(fsid).encode() + b'\nrootfstype=btrfs\n'
        start = data.find(line, BOOT, BOOT_END)
        if start < 0 or data.find(line, start+1, BOOT_END) >= 0:
            raise ValueError('missing or ambiguous Panther boot configuration')
        return fsid, start + len(ENV)


def assemble(donor, root, dest):
    old, offset = inspect(donor)
    if not root.is_file() or root.stat().st_size != END-ROOT:
        raise ValueError('incorrect root partition size')
    with root.open('rb') as fs, donor.open('rb') as src:
        fs.seek(65536 + 32)
        new = uuid.UUID(bytes=fs.read(16))
        if fs.read(24)[16:] != b'_BHRfS_M' or new == old or not new.int:
            raise ValueError('expected fresh Btrfs filesystem')
        fs.seek(0)
        with dest.open('xb') as out:
            # Only change the same-length UUID in the ext4 boot file.
            out.write(src.read(offset))
            out.write(str(new).encode())
            src.seek(offset+36)
            out.write(src.read(ROOT-offset-36))
            shutil.copyfileobj(fs, out, 1024*1024)
            src.seek(END)
            shutil.copyfileobj(src, out)
    if inspect(dest)[0] != new:
        raise ValueError('output boot/root mismatch')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('donor', type=Path)
    p.add_argument('--assemble', nargs=2, type=Path, metavar=('ROOT', 'OUTPUT'))
    args = p.parse_args()
    if args.assemble:
        assemble(args.donor, *args.assemble)
    else:
        print(*inspect(args.donor))
