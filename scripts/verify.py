"""Verify resolved ImageBuilder packages, AArch64 ELF core, and Panther X2 firmware."""
import argparse
import filecmp
import struct
import subprocess
import tempfile
import tarfile
import zlib
from pathlib import Path
from uuid import UUID

EM_AARCH64 = 183
SECTOR = 512
MIB = 1024 * 1024
BOOT_START = 16 * MIB // SECTOR
BOOT_BYTES = 64 * MIB
ROOT_START = BOOT_START + BOOT_BYTES // SECTOR
EXT4_COMPAT_RESIZE_INODE = 0x10
EXT4_INCOMPAT_64BIT = 0x80


def parse_manifest(manifest):
    installed = {}
    for line in manifest.splitlines():
        parts = line.split()
        if not parts:
            continue
        installed[parts[0]] = parts[-1] if len(parts) >= 3 and parts[1] == "-" else ""
    return installed


def check_packages(manifest, selection, openclash_tag=None, kernel_version=None):
    installed = parse_manifest(manifest)
    wanted = {token for line in selection.splitlines()
              if (token := line.strip()) and not token.startswith("#")}
    excluded = {pkg[1:] for pkg in wanted if pkg.startswith("-")}
    required = {pkg for pkg in wanted if not pkg.startswith("-")}
    excluded.update({"frpc", "frps", "ttyd", "luci-theme-material", "miniupnpd-nftables"})
    excluded.update("luci-app-" + name for name in
                    ("amlogic", "ttyd", "frpc", "frps", "samba4", "upnp", "ddns", "diskman"))
    missing = required - installed.keys()
    extra = excluded & installed.keys()
    if missing or extra:
        raise ValueError(f"Missing packages: {sorted(missing)}, unwanted: {sorted(extra)}")
    if openclash_tag:
        expected = openclash_tag.removeprefix("v")
        actual = installed.get("luci-app-openclash", "")
        if actual.split("-", 1)[0] != expected:
            raise ValueError(f"Expected OpenClash {openclash_tag}, found {actual!r}")
    if kernel_version:
        actual_kernel = installed.get("kernel", "")
        if not actual_kernel.startswith(f"{kernel_version}~"):
            raise ValueError(f"Expected kernel {kernel_version} with ImageBuilder ABI, found {actual_kernel!r}")


def check_aarch64_elf(path):
    with Path(path).open("rb") as f:
        header = f.read(20)
    if len(header) < 20:
        raise ValueError(f"Truncated binary: {path}")
    magic, elf_class, data_encoding, machine = struct.unpack("<4sBB12xH", header)
    if magic != b"\x7fELF" or elf_class != 2 or data_encoding != 1 or machine != EM_AARCH64:
        raise ValueError(f"Expected 64-bit little-endian AArch64 ELF: {path}")


def read_gpt(disk, sector, other):
    disk.seek(sector * SECTOR)
    header = bytearray(disk.read(92))
    if len(header) != 92 or header[:8] != b"EFI PART":
        raise ValueError(f"Missing GPT header at sector {sector}")
    size, crc = struct.unpack_from("<II", header, 12)
    header[16:20] = bytes(4)
    if size != len(header) or zlib.crc32(header) != crc:
        raise ValueError(f"Invalid GPT header checksum at sector {sector}")
    if struct.unpack_from("<QQ", header, 24) != (sector, other):
        raise ValueError("Invalid GPT header locations")
    start, count, size, crc = struct.unpack_from("<QIII", header, 72)
    if (start, count, size) != (2 if sector == 1 else sector - 32, 128, 128):
        raise ValueError("Unexpected GPT partition table layout")
    disk.seek(start * SECTOR)
    entries = disk.read(count * size)
    if zlib.crc32(entries) != crc or any(entries[2 * size:]):
        raise ValueError("Corrupt GPT entries or unexpected extra partitions")
    return entries


def check_rootfs(image, offset, overlay):
    # Read the embedded ext4 directly, without mounting or copying the partition.
    root = f"{image.resolve()}?offset={offset}"
    with tempfile.TemporaryDirectory() as tmp:
        paths = {f.relative_to(overlay) for f in overlay.rglob("*") if f.is_file()}
        config = Path("etc/config/openclash")
        for index, path in enumerate(sorted(paths | {config})):
            target = Path(tmp) / str(index)
            subprocess.run(["debugfs", "-R", f'dump -p "/{path}" {index}', root],
                           cwd=tmp, check=True, capture_output=True)
            # debugfs can return success for a missing path.
            if not target.is_file() or (path == config and not target.stat().st_size):
                raise ValueError(f"Missing or empty firmware file: /{path}")
            source = overlay / path
            if path in paths:
                if not filecmp.cmp(source, target, shallow=False):
                    raise ValueError(f"Unexpected firmware content: /{path}")
                if source.stat().st_mode & 0o100 and not target.stat().st_mode & 0o100:
                    raise ValueError(f"Not executable: /{path}")


def check_filesystem(stream, offset, magic):
    stream.seek(offset)
    if stream.read(len(magic)) != magic:
        raise ValueError("Expected FAT32 boot and ext4 root filesystems")


def check_ext4_resize_inode(stream, offset):
    stream.seek(offset + 1024)
    sb = stream.read(1024)
    if len(sb) != 1024 or struct.unpack_from("<H", sb, 56)[0] != 0xEF53:
        raise ValueError("Expected FAT32 boot and ext4 root filesystems")
    feat_compat, feat_incompat = struct.unpack_from("<II", sb, 92)
    reserved_gdt = struct.unpack_from("<H", sb, 206)[0]
    if not (feat_compat & EXT4_COMPAT_RESIZE_INODE):
        if reserved_gdt:
            raise ValueError("Unexpected reserved GDT blocks without resize_inode")
        return

    blocks_lo = struct.unpack_from("<I", sb, 4)[0]
    first_data_block, log_block_size = struct.unpack_from("<II", sb, 20)
    blocks_per_group = struct.unpack_from("<I", sb, 32)[0]
    rev_level = struct.unpack_from("<I", sb, 76)[0]
    inode_size = struct.unpack_from("<H", sb, 88)[0] if rev_level else 128
    desc_size = struct.unpack_from("<H", sb, 254)[0]
    if feat_incompat & EXT4_INCOMPAT_64BIT and desc_size >= 64:
        blocks = blocks_lo | (struct.unpack_from("<I", sb, 336)[0] << 32)
    else:
        blocks = blocks_lo
        desc_size = 32
    if log_block_size > 6:
        raise ValueError("Invalid ext4 block size")
    block_size = 1024 << log_block_size
    addr_per_block = block_size // 4
    if not (blocks > first_data_block and blocks_per_group and inode_size >= 128
            and 0 < reserved_gdt <= addr_per_block):
        raise ValueError("Invalid ext4 resize_inode superblock geometry")

    groups = (blocks - first_data_block + blocks_per_group - 1) // blocks_per_group
    old_gdb = (groups * desc_size + block_size - 1) // block_size
    first_reserved = first_data_block + 1 + old_gdb
    stream.seek(offset + (first_data_block + 1) * block_size)
    gd0 = stream.read(desc_size)
    if len(gd0) != desc_size:
        raise ValueError("Truncated ext4 group descriptor table")
    inode_table = struct.unpack_from("<I", gd0, 8)[0]
    if feat_incompat & EXT4_INCOMPAT_64BIT and desc_size >= 64:
        inode_table |= struct.unpack_from("<I", gd0, 40)[0] << 32

    stream.seek(offset + inode_table * block_size + 6 * inode_size)
    ino7 = stream.read(inode_size)
    if len(ino7) != inode_size:
        raise ValueError("Truncated ext4 resize_inode")
    dind_block = struct.unpack_from("<I", ino7, 40 + 13 * 4)[0]
    if not dind_block:
        raise ValueError("Missing ext4 resize_inode dind block")

    stream.seek(offset + dind_block * block_size)
    dind_raw = stream.read(block_size)
    if len(dind_raw) != block_size:
        raise ValueError("Truncated ext4 resize_inode dind block")
    dind = struct.unpack(f"<{addr_per_block}I", dind_raw)
    expected = {(old_gdb + i) % addr_per_block: first_reserved + i for i in range(reserved_gdt)}
    actual = {idx: blk for idx, blk in enumerate(dind) if blk}
    if actual != expected:
        raise ValueError("Corrupt ext4 resize_inode reserved GDT mapping")


def check_emmc(image, loader_dir, root_bytes):
    last = ROOT_START + root_bytes // SECTOR + 32
    if image.stat().st_size != (last + 1) * SECTOR:
        raise ValueError("Unexpected eMMC image size")
    with image.open("rb") as disk:
        mbr = disk.read(SECTOR)
        if mbr[450] != 0xEE or mbr[510:] != b"\x55\xaa":
            raise ValueError("Missing protective MBR")
        entries = read_gpt(disk, 1, last)
        if entries != read_gpt(disk, last, 1):
            raise ValueError("Primary and backup GPT entries differ")
        if (entries[:16] != UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b").bytes_le
                or entries[128:144] != UUID("0fc63daf-8483-4772-8e79-3d69d8477de4").bytes_le):
            raise ValueError("Expected EFI system and Linux filesystem GPT partitions")
        if (struct.unpack_from("<QQ", entries, 32) != (BOOT_START, ROOT_START - 1)
                or struct.unpack_from("<QQ", entries, 160) != (ROOT_START, last - 33)):
            raise ValueError("Unexpected Panther X2 partition boundaries")
        for sector, name in ((64, "idbloader.img"), (16384, "u-boot.itb")):
            data = (loader_dir / name).read_bytes()
            disk.seek(sector * SECTOR)
            if not data or disk.read(len(data)) != data:
                raise ValueError(f"Incorrect {name} at sector {sector}")
        check_filesystem(disk, BOOT_START * SECTOR + 82, b"FAT32")
        check_ext4_resize_inode(disk, ROOT_START * SECTOR)
        return ROOT_START * SECTOR


def check_sysupgrade(upgrade, root_bytes):
    prefix = "sysupgrade-panther_x2/"
    control = b"BOARD=panther_x2\n"
    expected = [(prefix + "CONTROL", len(control)), (prefix + "kernel", BOOT_BYTES),
                (prefix + "root", root_bytes)]
    with tarfile.open(upgrade, "r:") as archive:
        members = [m for m in archive if not (m.isdir() and m.name == prefix[:-1])]
        if (not all(m.isfile() for m in members)
                or sorted((m.name, m.size) for m in members) != expected):
            raise ValueError("Unexpected Panther X2 sysupgrade payloads or sizes")
        if archive.extractfile(prefix + "CONTROL").read() != control:
            raise ValueError("Invalid sysupgrade CONTROL")
        check_filesystem(archive.extractfile(prefix + "kernel"), 82, b"FAT32")
        check_ext4_resize_inode(archive.extractfile(prefix + "root"), 0)
        return archive.getmember(prefix + "root").offset_data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--packages", type=Path, default=Path("config/panther-x2.config"))
    parser.add_argument("--openclash-tag")
    parser.add_argument("--kernel-version")
    parser.add_argument("--check-elf", type=Path)
    parser.add_argument("--emmc", type=Path)
    parser.add_argument("--sysupgrade", type=Path)
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--loader-dir", type=Path)
    parser.add_argument("--rootfs-mib", type=int)
    args = parser.parse_args()
    firmware = (args.emmc, args.sysupgrade, args.loader_dir, args.rootfs_mib, args.overlay)
    if any(firmware):
        if not all(firmware) or args.rootfs_mib < 1 or not args.overlay.is_dir():
            parser.error("Firmware checks require --emmc, --sysupgrade, --loader-dir, --overlay and --rootfs-mib")
        size = args.rootfs_mib * MIB
        check_rootfs(args.emmc, check_emmc(args.emmc, args.loader_dir, size), args.overlay)
        check_rootfs(args.sysupgrade, check_sysupgrade(args.sysupgrade, size), args.overlay)
    elif not (args.manifest or args.check_elf):
        parser.error("Specify a manifest, ELF binary or firmware files")
    if args.manifest:
        check_packages(args.manifest.read_text(), args.packages.read_text(),
                       args.openclash_tag, args.kernel_version)
    if args.check_elf:
        check_aarch64_elf(args.check_elf)
