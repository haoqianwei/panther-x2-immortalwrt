"""Stream the verified Panther kernel module tree as a tar archive."""
import io
import sys
import tarfile
from pathlib import Path

from dissect.btrfs import Btrfs
from dissect.util.stream import RangeStream

from image import ROOT, END, inspect


def copy_tree(node, dest, tar):
    for name, entry in node.iterdir():
        if name in ('.', '..'):
            continue
        if not name or '/' in name:
            raise ValueError(f'Invalid module name {name!r}')
        path = dest / name
        item = tarfile.TarInfo(str(path))
        if entry.is_dir():
            copy_tree(entry, path, tar)
        elif entry.is_symlink():
            target = Path(entry.link)
            if target.is_absolute() or '..' in target.parts:
                raise ValueError(f'External link in {path}')
            item.type = tarfile.SYMTYPE
            item.linkname = entry.link
            tar.addfile(item)
        elif entry.is_file():
            data = entry.open().read()
            if len(data) != entry.size or (name.endswith('.ko') and not data.startswith(b'\x7fELF')):
                raise ValueError(f'Invalid module file {path}')
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
        else:
            raise ValueError(f'Unexpected entry {path}')


if __name__ == '__main__':
    image = Path(sys.argv[1])
    kernel = sys.argv[2]
    inspect(image)
    with image.open('rb') as src, tarfile.open(fileobj=sys.stdout.buffer, mode='w|') as archive:
        fs = Btrfs(RangeStream(src, ROOT, END - ROOT))
        copy_tree(fs.get('/lib/modules/' + kernel), Path('.'), archive)
