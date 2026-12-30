import gzip
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest
import zlib
from pathlib import Path

from scripts.configure import configure
from scripts.verify import (
    EM_AARCH64,
    MIB,
    check_aarch64_elf,
    check_emmc,
    check_ext4_resize_inode,
    check_packages,
    check_rootfs,
    check_sysupgrade,
)


ROOT_MIB = 192


def make_elf(elf_class=2, data_encoding=1, machine=EM_AARCH64):
    return struct.pack("<4sBB12xH", b"\x7fELF", elf_class, data_encoding, machine) + b"\x00" * 44


def make_emmc(image, loader, root_start=163840):
    # Sparse files keep the real sector offsets without allocating the payloads.
    loader.mkdir(parents=True, exist_ok=True)
    last = 163840 + ROOT_MIB * 2048 + 32
    entries = bytearray(128 * 128)
    entries[:16] = bytes.fromhex("28732ac11ff8d211ba4b00a0c93ec93b")
    entries[128:144] = bytes.fromhex("af3dc60f838472478e793d69d8477de4")
    struct.pack_into("<QQ", entries, 32, 32768, 163839)
    struct.pack_into("<QQ", entries, 160, root_start, last - 33)
    with image.open("wb") as disk:
        disk.seek(450)
        disk.write(b"\xee")
        disk.seek(510)
        disk.write(b"\x55\xaa")
        for sector, start in ((1, 2), (last, last - 32)):
            header = bytearray(92)
            struct.pack_into("<8sII", header, 0, b"EFI PART", 65536, 92)
            struct.pack_into("<QQ", header, 24, sector, last + 1 - sector)
            struct.pack_into("<QIII", header, 72, start, 128, 128, zlib.crc32(entries))
            struct.pack_into("<I", header, 16, zlib.crc32(header))
            disk.seek(sector * 512)
            disk.write(header)
            disk.seek(start * 512)
            disk.write(entries)
        for sector, name in ((64, "idbloader.img"), (16384, "u-boot.itb")):
            (loader / name).write_bytes(name.encode())
            disk.seek(sector * 512)
            disk.write(name.encode())
        disk.seek(16 * MIB + 82)
        disk.write(b"FAT32")
        disk.seek(80 * MIB + 1080)
        disk.write(b"\x53\xef")
        disk.truncate((last + 1) * 512)


def make_upgrade(upgrade, *, board=b"panther_x2", boot=b"FAT32", root_mib=ROOT_MIB, extra=False):
    with upgrade.open("wb") as archive:
        def member(name, size, offset, data):
            info = tarfile.TarInfo("sysupgrade-panther_x2/" + name)
            info.size = size
            archive.write(info.tobuf())
            start = archive.tell()
            archive.seek(start + offset)
            archive.write(data)
            archive.seek(start + (size + 511) // 512 * 512)

        control = b"BOARD=" + board + b"\n"
        member("CONTROL", len(control), 0, control)
        member("kernel", 64 * MIB, 82, boot)
        member("root", root_mib * MIB, 1080, b"\x53\xef")
        if extra:
            member("u-boot.itb", 6, 0, b"loader")
        archive.write(bytes(1024) + b"metadata")


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_configure(self):
        tree = self.tmp / "openwrt"
        configure(tree, "10.0.0.5", "10.0.0.1")
        self.assertFalse((tree / ".config").exists())
        init = (tree / "files/etc/uci-defaults/99-panther-init").read_text()
        self.assertNotIn("__LAN_", init)
        self.assertIn("10.0.0.5", init)
        self.assertIn("10.0.0.1", init)
        for rel in (
            "files/etc/sysctl.d/99-panther.conf",
            "files/usr/libexec/platform/packet-steering.sh",
            "files/etc/uci-defaults/zz-panther-openclash",
            "files/etc/openclash/custom/openclash_custom_overwrite.sh",
            "files/usr/sbin/expand-rootfs",
        ):
            self.assertTrue((tree / rel).is_file())

    def test_bad_inputs(self):
        for ip in ("10.0.0.1", "10.0.0.255", "10.0.0.0", "10.0.1.2", "$(false)", "bad"):
            with self.assertRaises(ValueError):
                configure(self.tmp, ip, "10.0.0.1")
        self.assertFalse((self.tmp / "files").exists())

    def test_package_selection(self):
        selection = Path("config/panther-x2.config").read_text()
        manifest = "".join(
            f"{p} - 1\n" for p in selection.splitlines()
            if p.strip() and not p.strip().startswith(("-", "#"))
        )
        manifest += "kernel - 6.12.103~abc123-r1\n"
        check_packages(manifest, selection, kernel_version="6.12.103")
        check_packages(
            manifest.replace("luci-app-openclash - 1", "luci-app-openclash - 0.48.002-r1"),
            selection, openclash_tag="v0.48.002", kernel_version="6.12.103",
        )
        with self.assertRaisesRegex(ValueError, "Expected OpenClash"):
            check_packages(
                manifest.replace("luci-app-openclash - 1", "luci-app-openclash - 0.47.156"),
                selection, openclash_tag="v0.48.002",
            )
        with self.assertRaisesRegex(ValueError, "Expected kernel"):
            check_packages(manifest, selection, kernel_version="6.12.104")
        for bad in (
            manifest.replace("luci-app-openclash ", "other "),
            manifest.replace("automount - 1\n", ""),
            manifest + "luci-app-frpc - 1\n",
            manifest + "luci-app-amlogic - 1\n",
        ):
            with self.assertRaises(ValueError):
                check_packages(bad, selection)

    def test_check_aarch64_elf(self):
        valid = self.tmp / "clash_meta"
        valid.write_bytes(make_elf())
        check_aarch64_elf(valid)
        for name, payload in (
            ("x86_64", make_elf(machine=62)),
            ("arm32", make_elf(elf_class=1, machine=40)),
            ("big_endian", make_elf(data_encoding=2)),
            ("not_elf", b"#!/bin/sh\nexit 0\n" + b"0" * 32),
            ("truncated", b"\x7fELF"),
        ):
            bad = self.tmp / name
            bad.write_bytes(payload)
            with self.assertRaises(ValueError):
                check_aarch64_elf(bad)

    def test_emmc(self):
        image = self.tmp / "emmc.img"
        loader = self.tmp / "ophub"
        make_emmc(image, loader)
        check_emmc(image, loader, ROOT_MIB * MIB)
        for offset in (450, 510, 512, 1024, 64 * 512, 16384 * 512, 16 * MIB + 82,
                       80 * MIB + 1080, image.stat().st_size - 512):
            with self.subTest(offset=offset):
                with image.open("r+b") as disk:
                    disk.seek(offset)
                    disk.write(b"!")
                with self.assertRaises(ValueError):
                    check_emmc(image, loader, ROOT_MIB * MIB)
                make_emmc(image, loader)
        make_emmc(image, loader, root_start=163841)
        with self.assertRaisesRegex(ValueError, "boundaries"):
            check_emmc(image, loader, ROOT_MIB * MIB)

    def test_sysupgrade(self):
        upgrade = self.tmp / "sysupgrade.tar"
        make_upgrade(upgrade)
        check_sysupgrade(upgrade, ROOT_MIB * MIB)
        for kwargs in (dict(board=b"otherboard"), dict(boot=b"FAT16"),
                       dict(root_mib=ROOT_MIB - 1), dict(extra=True)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                make_upgrade(upgrade, **kwargs)
                check_sysupgrade(upgrade, ROOT_MIB * MIB)

    def test_ext4_resize_inode(self):
        def make_ext4(*, block_size=4096, blocks=49152, blocks_per_group=32768,
                      compat=0x10, incompat=0, desc_size=32, inode_size=256,
                      reserved_gdt=15, dind_entries=None, dind_block=40):
            first_data = 1 if block_size == 1024 else 0
            log_bs = {1024: 0, 2048: 1, 4096: 2}[block_size]
            inode_table = 20
            buf = bytearray((max(dind_block, inode_table + 1) + 2) * block_size)
            struct.pack_into("<I", buf, 1024 + 4, blocks)
            struct.pack_into("<II", buf, 1024 + 20, first_data, log_bs)
            struct.pack_into("<I", buf, 1024 + 32, blocks_per_group)
            struct.pack_into("<H", buf, 1024 + 56, 0xEF53)
            struct.pack_into("<I", buf, 1024 + 76, 1)
            struct.pack_into("<H", buf, 1024 + 88, inode_size)
            struct.pack_into("<II", buf, 1024 + 92, compat, incompat)
            struct.pack_into("<H", buf, 1024 + 206, reserved_gdt)
            struct.pack_into("<H", buf, 1024 + 254, desc_size)
            gdt_off = (first_data + 1) * block_size
            struct.pack_into("<I", buf, gdt_off + 8, inode_table)
            ino7_off = inode_table * block_size + 6 * inode_size
            struct.pack_into("<I", buf, ino7_off + 40 + 13 * 4, dind_block)
            if dind_block and dind_entries:
                for idx, blk in dind_entries.items():
                    struct.pack_into("<I", buf, dind_block * block_size + idx * 4, blk)
            path = self.tmp / "fs.ext4"
            path.write_bytes(buf)
            return path

        # Valid 4K resize_inode (dind[1..15] -> blocks 2..16).
        good_4k = make_ext4(dind_entries={i: i + 1 for i in range(1, 16)})
        with good_4k.open("rb") as f:
            check_ext4_resize_inode(f, 0)

        # Valid 1K 64-bit resize_inode (first_data_block=1, dind[1..127] -> blocks 3..129).
        good_1k = make_ext4(
            block_size=1024, blocks=16384, blocks_per_group=8192,
            incompat=0x80, desc_size=64, inode_size=128, reserved_gdt=127,
            dind_entries={i: i + 2 for i in range(1, 128)}, dind_block=200,
        )
        with good_1k.open("rb") as f:
            check_ext4_resize_inode(f, 0)

        # Disabled resize_inode with zero reserved_gdt_blocks (meta_bg online resize).
        no_rsv = make_ext4(compat=0, reserved_gdt=0, dind_block=0)
        with no_rsv.open("rb") as f:
            check_ext4_resize_inode(f, 0)

        # Corrupt make_ext4fs dind: dind[0]=2, dind[1]=2..dind[14]=15, dind[15]=0.
        corrupt = {0: 2, **{i: i + 1 for i in range(1, 15)}}
        bad_dind = make_ext4(dind_entries=corrupt)
        with bad_dind.open("rb") as f, self.assertRaisesRegex(ValueError, "Corrupt ext4 resize_inode"):
            check_ext4_resize_inode(f, 0)

        # Nonzero reserved_gdt_blocks without resize_inode feature.
        bad_rsv = make_ext4(compat=0, reserved_gdt=15, dind_block=0)
        with bad_rsv.open("rb") as f, self.assertRaisesRegex(ValueError, "without resize_inode"):
            check_ext4_resize_inode(f, 0)

        # Missing dind block when resize_inode is enabled.
        bad_missing = make_ext4(dind_block=0)
        with bad_missing.open("rb") as f, self.assertRaisesRegex(ValueError, "Missing ext4 resize_inode"):
            check_ext4_resize_inode(f, 0)

    def make_rootfs(self):
        tree = self.tmp / "source"
        configure(tree, "192.168.1.250", "192.168.1.1")
        overlay = tree / "files"
        core = overlay / "etc/openclash/core/clash_meta"
        core.parent.mkdir()
        core.write_bytes(make_elf())
        core.chmod(0o755)
        (overlay / "etc/marker").touch()
        config = overlay / "etc/config/openclash"
        config.parent.mkdir()
        config.write_text("config openclash config")
        root = self.tmp / "test.ext4"
        subprocess.run(["mke2fs", "-q", "-F", "-t", "ext4", "-d", overlay, root, "16M"], check=True)
        config.unlink()
        return root, overlay

    def test_final_rootfs(self):
        root, overlay = self.make_rootfs()

        def verify():
            check_rootfs(root, 0, overlay)

        verify()
        script = overlay / "etc/uci-defaults/99-panther-init"
        original = script.read_bytes()
        script.write_bytes(original.replace(b"192.168.1.250", b"192.168.1.251"))
        with self.assertRaisesRegex(ValueError, "Unexpected firmware content"):
            verify()
        script.write_bytes(original)
        for command, error in (("set_inode_field /etc/openclash/core/clash_meta mode 0100644", "Not executable"),
                               ("rm /etc/openclash/core/clash_meta", "Missing or empty.*clash_meta"),
                               ("set_inode_field /etc/config/openclash size 0", "Missing or empty.*config/openclash")):
            subprocess.run(["debugfs", "-w", "-R", command, root], check=True, capture_output=True)
            with self.assertRaisesRegex(ValueError, error):
                verify()

    def test_imagebuilder_build(self):
        for name in ("files", "LICENSE", "NOTICE"):
            (self.tmp / name).symlink_to(Path(name).resolve())
        shutil.copytree("config", self.tmp / "config")
        shutil.copytree("scripts", self.tmp / "scripts")
        tools = self.tmp / "bin"
        tools.mkdir()

        ib = self.tmp / "builder"
        (ib / "packages").mkdir(parents=True)
        (ib / "packages/kernel-6.12.103~test-r1.apk").write_bytes(b"kernel")
        (ib / ".config").write_text(
            "CONFIG_SIGNATURE_CHECK=y\nCONFIG_USE_APK=y\n"
            "CONFIG_TARGET_rockchip_armv8_DEVICE_panther_x2=y\n"
            "CONFIG_TARGET_ROOTFS_EXT4FS=y\n"
        )
        (ib / "repositories").write_text("https://example.invalid/luci/packages.adb\n")
        metadata = "IMMORTAL_TAG=v25.12.2\nIMMORTAL_COMMIT=" + "a" * 40 + "\nKERNEL_VERSION=6.12.103\n"
        (ib / "versions.env").write_text(metadata)

        host_bin = ib / "staging_dir/host/bin"
        host_bin.mkdir(parents=True)
        apk = host_bin / "apk"
        apk.write_text("""#!/bin/sh -e
test "$1" = adbsign
test "$3" = --sign
test -s "$4"
grep -qx 'test apk' "$5"
echo signed > "$5"
""")
        apk.chmod(0o755)
        fwtool = host_bin / "fwtool"
        fwtool.write_text("""#!/bin/sh -e
test "$1" = -q
test "$2" = -i
case "$4" in *-ext4-sysupgrade.tar) ;; *) exit 1 ;; esac
printf '{"supported_devices":["%s"]}\\n' "${FWTOOL_BOARD:-panther,x2}" > "$3"
""")
        fwtool.chmod(0o755)

        sample_img = self.tmp / "sample.img"
        sample_tar = self.tmp / "sample.tar"
        make_emmc(sample_img, ib / "target/linux/rockchip/image/ophub")
        make_upgrade(sample_tar)
        root, _ = self.make_rootfs()
        with tarfile.open(sample_tar) as archive:
            offset = archive.getmember("sysupgrade-panther_x2/root").offset_data
        for path, start in ((sample_img, 80 * MIB), (sample_tar, offset)):
            with path.open("r+b") as dest, root.open("rb") as src:
                dest.seek(start)
                shutil.copyfileobj(src, dest)
        (ib / "Makefile").write_text(f"""
_check_keys:
\t@mkdir -p keys
\t@echo key > keys/local-private-key.pem
image manifest:
\t@test "$(PROFILE)" = panther_x2
\t@echo index > packages/packages.adb
\t@echo "$(MESSAGE)"
\t@grep -qx signed "$(filter %.apk,$(PACKAGES))"
\t@test -z "$(filter luci-app-openclash,$(PACKAGES))"
\t@for pkg in $(filter-out -% %.apk,$(PACKAGES)); do echo "$$pkg - 1"; done > test.manifest
\t@echo "luci-app-openclash - $$VERSION" >> test.manifest
\t@echo "kernel - $$KERNEL~test-r1" >> test.manifest
ifeq ($(MAKECMDGOALS),image)
\t@test "$(ROOTFS_PARTSIZE)" = {ROOT_MIB}
\t@test -x "$(FILES)/etc/openclash/core/clash_meta"
\t@grep -q '192.168.1.250' "$(FILES)/etc/uci-defaults/99-panther-init"
\t@mkdir -p bin/targets/rockchip/armv8
\t@cp test.manifest bin/targets/rockchip/armv8/immortalwrt-rockchip-armv8.manifest
\t@ln -s {sample_img} bin/targets/rockchip/armv8/immortalwrt-rockchip-armv8-panther_x2-ext4-emmc.img
ifneq ($(MESSAGE),omit_upgrade)
\t@ln -s {sample_tar} bin/targets/rockchip/armv8/immortalwrt-rockchip-armv8-panther_x2-ext4-sysupgrade.tar
endif
else
\t@test -z "$(FILES)"
\t@cat test.manifest
endif
""")
        archive = self.tmp / "imagebuilder.tar.zst"

        def pack():
            subprocess.run(["tar", "-cf", "builder.tar", "builder"], cwd=self.tmp, check=True)
            subprocess.run(["zstd", "-fq", "builder.tar", "-o", archive], cwd=self.tmp, check=True)

        pack()
        (self.tmp / "plugin").write_bytes(b"test apk\n")
        core = self.tmp / "meta.gz"
        core.write_bytes(gzip.compress(make_elf()))
        stubs = {
            "bin/git": 'test "$1" = rev-parse; echo deadbeef',
            "bin/curl": """
case "$4" in
    */mihomo-linux-arm64-*.gz) cp meta.gz "$6" ;;
    */imagebuilder.tar.zst) cp imagebuilder.tar.zst "$6" ;;
    */luci-app-openclash-*.apk) cp plugin "$6" ;;
    *) exit 1 ;;
esac""",
        }
        for name, body in stubs.items():
            path = self.tmp / name
            path.write_text("#!/bin/sh -e\n" + body + "\n")
            path.chmod(0o755)

        versions = self.tmp / "config/versions.env"
        oc_ver = next(line.split("=v")[1] for line in versions.read_text().splitlines()
                      if line.startswith("OPENCLASH_TAG="))

        def run(*args, kernel="6.12.103", message="ok", plugin=oc_ver, board="panther,x2"):
            return subprocess.run(
                ["bash", "scripts/build.sh", *args],
                cwd=self.tmp,
                env=dict(
                    PATH=f"{tools}:{os.environ['PATH']}",
                    VERSION=plugin,
                    KERNEL=kernel,
                    MESSAGE=message,
                    FWTOOL_BOARD=board,
                ),
                capture_output=True,
                text=True,
            )

        pins = versions.read_text()
        ib_tag = next(line.split("=")[1] for line in pins.splitlines() if line.startswith("IB_TAG="))
        self.assertRegex(pins, r"(?m)^IB_SHA256=[a-f0-9]{64}$")
        versions.write_text(pins + "\nIB_TAG=\n")
        self.assertIn("Set IB_TAG", run().stderr)
        versions.write_text(pins)
        with versions.open("a") as f:
            for key, path in (("IB", archive), ("OPENCLASH", self.tmp / "plugin"), ("MIHOMO", core)):
                f.write(f"{key}_SHA256={hashlib.sha256(path.read_bytes()).hexdigest()}\n")

        # Corrupt OpenClash APK fails SHA256 verification.
        (self.tmp / "plugin").write_bytes(b"corrupt")
        self.assertNotEqual(run().returncode, 0)
        self.assertFalse((self.tmp / "out").exists())
        (self.tmp / "plugin").write_bytes(b"test apk\n")

        # Build log ERROR fails build.
        self.assertNotEqual(run(message="ERROR: broken APK index").returncode, 0)
        self.assertFalse((self.tmp / "out").exists())

        # --check-packages skips mihomo download and does not create out/.
        valid_core = core.read_bytes()
        core.rename(self.tmp / "hidden.gz")
        result = run("--check-packages")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Expected OpenClash", run("--check-packages", plugin="0.1").stderr)
        self.assertFalse((self.tmp / "out").exists())

        # Wrong ELF architecture for mihomo fails verification.
        wrong_elf = gzip.compress(make_elf(machine=62))
        core.write_bytes(wrong_elf)
        with versions.open("a") as f:
            f.write(f"MIHOMO_SHA256={hashlib.sha256(wrong_elf).hexdigest()}\n")
        self.assertIn("AArch64 ELF", run().stderr)
        self.assertFalse((self.tmp / "out").exists())

        # Restore valid mihomo core and test full build.
        core.write_bytes(valid_core)
        with versions.open("a") as f:
            f.write(f"MIHOMO_SHA256={hashlib.sha256(valid_core).hexdigest()}\n")
        self.assertIn("Expected one Panther X2", run(message="omit_upgrade").stderr)
        self.assertIn("Invalid Panther X2 sysupgrade metadata", run(board="other,board").stderr)
        self.assertFalse((self.tmp / "out").exists())

        result = run()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        info = json.loads((self.tmp / "out/build-info.json").read_text())
        self.assertEqual(info["tag"], "v25.12.2-local")
        self.assertEqual(info["imagebuilder"], ib_tag)
        self.assertEqual(info["rootfs_mib"], ROOT_MIB)
        self.assertEqual(info["kernel"], "6.12.103")
        self.assertEqual(info["openclash"], oc_ver)
        self.assertEqual(info["project"], "deadbeef")
        self.assertIn(metadata, (self.tmp / "out/versions.env").read_text())
        out = self.tmp / "out"
        emmc = "panther-x2-v25.12.2-local-ext4-emmc.img"
        upgrade = "panther-x2-v25.12.2-local-ext4-sysupgrade.tar"
        self.assertEqual((out / emmc).stat().st_size, sample_img.stat().st_size)
        with (out / upgrade).open("rb") as f:
            f.seek(-8, os.SEEK_END)
            self.assertEqual(f.read(), b"metadata")
        sums = (out / "sha256sums.txt").read_text().splitlines()
        self.assertEqual([line.split()[1] for line in sums], [emmc, upgrade])
        shutil.rmtree(self.tmp / "out")

        # A good installation image must not hide an incomplete upgrade payload.
        make_upgrade(sample_tar)
        self.assertIn("Missing or empty firmware file", run().stderr)
        self.assertFalse((self.tmp / "out").exists())

        # Kernel mismatch and missing ABI package are rejected.
        self.assertIn("Expected kernel", run(kernel="6.12.104").stderr)
        self.assertIn("Missing ImageBuilder kernel package", run("--check-packages", kernel="6.12.103~other").stderr)

        # Injected shell command in ImageBuilder versions.env is never executed.
        (ib / "versions.env").write_text(metadata.replace("v25.12.2", "$(touch injected)"))
        pack()
        with versions.open("a") as f:
            f.write(f"IB_SHA256={hashlib.sha256(archive.read_bytes()).hexdigest()}\n")
        self.assertIn("Invalid ImageBuilder", run().stderr)
        self.assertFalse((self.tmp / "injected").exists())

        # Unexpected remote target feed is rejected.
        (ib / "versions.env").write_text(metadata)
        (ib / "repositories").write_text(
            "https://example.invalid/luci/packages.adb\n"
            "https://example.invalid/targets/rockchip/armv8/packages/packages.adb\n"
        )
        pack()
        with versions.open("a") as f:
            f.write(f"IB_SHA256={hashlib.sha256(archive.read_bytes()).hexdigest()}\n")
        self.assertIn("Unexpected remote target", run().stderr)

    def test_init(self):
        fake = self.tmp / "uci"
        fake.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
    '-q show firewall') echo "firewall.@zone[2].name='lan'" ;;
    '-q get firewall.@zone[2]') echo zone ;;
    'get firewall.@zone[2].network') echo "${NETWORKS:-lan}" ;;
    'set firewall.lan6_drop.target=DROP') [ "$FAIL" != "drop" ] ;;
    'commit firewall') [ "$FAIL" != "firewall" ] ;;
    '-q show network') echo "network.@device[0].name='br-lan'" ;;
    '-q get network.globals.ula_prefix') echo "fd00::/48" ;;
    'commit network') exit "$FAIL" ;;
esac
""")
        fake.chmod(0o755)
        initd = self.tmp / "init.d"
        initd.mkdir()
        svc_log = self.tmp / "svc.log"
        script_path = initd / "odhcpd"
        script_path.write_text('#!/bin/sh\necho "odhcpd $*" >> "$SVC_LOG"\n')
        script_path.chmod(0o755)
        backup = self.tmp / "sysupgrade.tgz"
        init_script = (
            Path("files/etc/uci-defaults/99-panther-init").read_text()
            .replace("/etc/init.d/", f"{initd}/")
            .replace("/sysupgrade.tgz", str(backup))
        )
        log = self.tmp / "log"
        for fail in ("0", "1", "firewall", "drop"):
            log.write_text("")
            svc_log.write_text("")
            result = subprocess.run(
                ["sh", "-c", init_script],
                env=dict(os.environ, PATH=f"{self.tmp}:/usr/bin:/bin",
                         LOG=str(log),
                         SVC_LOG=str(svc_log), FAIL=fail),
            )
            self.assertEqual(result.returncode, int(fail != "0"))
            recorded = log.read_text()
            self.assertIn("set system.@system[0].hostname=Panther-X2", recorded)
            self.assertIn("delete network.@device[0]", recorded)
            self.assertIn("set network.globals.packet_steering=1", recorded)
            self.assertIn("set network.globals.steering_flows=4096", recorded)
            self.assertIn("delete network.globals.ula_prefix", recorded)
            self.assertIn("set firewall.@defaults[0].fullcone=0", recorded)
            self.assertIn("set firewall.@zone[2].masq=1", recorded)
            self.assertIn("set dhcp.@dnsmasq[0].dns_redirect=0", recorded)
            if fail in ("firewall", "drop"):
                self.assertNotIn("set network.lan6", recorded)
                self.assertNotIn("commit network", recorded)
            if fail == "0":
                self.assertLess(recorded.index("commit firewall"), recorded.index("set network.lan6="))
                self.assertIn("set network.lan6.device=@lan", recorded)
                self.assertIn("set network.lan6.proto=dhcpv6", recorded)
                self.assertIn("set network.lan6.reqprefix=no", recorded)
                self.assertIn("set network.lan6.peerdns=0", recorded)
                self.assertIn("add_list firewall.@zone[2].network=lan6", recorded)
                drop = recorded.index("set firewall.lan6_drop=rule")
                for rule in ("lan6_dhcp", "lan6_icmp"):
                    self.assertIn(f"set firewall.{rule}=rule", recorded[:drop])
                    self.assertIn(f"set firewall.{rule}.target=ACCEPT", recorded)
                self.assertIn("set firewall.lan6_drop.family=ipv6", recorded)
                self.assertIn("set firewall.lan6_drop.target=DROP", recorded)
                self.assertEqual(svc_log.read_text().splitlines(), ["odhcpd disable"])

        # Existing lan6 is not duplicated.
        log.write_text("")
        result = subprocess.run(
            ["sh", "-c", init_script],
            env=dict(os.environ, PATH=f"{self.tmp}:/usr/bin:/bin",
                     LOG=str(log),
                     SVC_LOG=str(svc_log), FAIL="0", NETWORKS="lan lan6"),
        )
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("add_list firewall.@zone[2].network=lan6", log.read_text())

        # Restore skips network defaults even when the password script must retry.
        backup.touch()
        log.write_text("")
        svc_log.write_text("")
        subprocess.run(
            ["sh", "-c", init_script], check=True,
            env=dict(os.environ, PATH=f"{self.tmp}:/usr/bin:/bin",
                     LOG=str(log), SVC_LOG=str(svc_log)),
        )
        self.assertEqual(log.read_text(), "")
        self.assertEqual(svc_log.read_text(), "")

    def test_password_defaults(self):
        shadow = self.tmp / "shadow"
        script = Path("files/etc/uci-defaults/99-panther-password").read_text()
        script = script.replace("/etc/shadow", str(shadow)).replace("/sysupgrade.tgz", str(self.tmp / "sysupgrade.tgz"))
        mocks = """
sleep() { :; }
passwd() { echo "$1" >&2; cat >&2; return "$FAIL"; }
uci() { exit 99; }
"""
        def apply(fail=0):
            return subprocess.run(["sh", "-c", mocks + script], capture_output=True, text=True,
                                  env=dict(os.environ, FAIL=str(fail)))

        backup = self.tmp / "sysupgrade.tgz"
        backup.touch()
        for password in ("$5$salt$hash", "!", "*"):
            shadow.write_text(f"root:{password}:0:99999:7:::\n")
            result = apply()
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stderr, "")
        shadow.write_text("root:::0:99999:7:::\n")
        self.assertEqual(apply(fail=1).returncode, 1)
        backup.unlink()
        result = apply()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "root\npassword\npassword\n")

    def test_openclash_defaults(self):
        oc_cfg = self.tmp / "openclash"
        backup = self.tmp / "sysupgrade.tgz"
        oc_script = (
            Path("files/etc/uci-defaults/zz-panther-openclash").read_text()
            .replace("/etc/config/openclash", str(oc_cfg))
            .replace("/sysupgrade.tgz", str(backup))
        )
        script = f"""
            fail=$1
            uci() {{
                echo "$@"
                [ "$2" != "$fail" ]
            }}
            {oc_script}
        """

        def apply(fail=""):
            return subprocess.run(["sh", "-c", script, "boot", fail], capture_output=True, text=True)

        # Keep the defaults script for retry on a broken first boot.
        absent = apply()
        self.assertNotEqual(absent.returncode, 0)
        self.assertIn("Missing OpenClash", absent.stderr)
        self.assertEqual(absent.stdout, "")

        oc_cfg.write_text("config openclash config\n")
        success = apply()
        self.assertEqual(success.returncode, 0, success.stderr)
        for line in (
            "set openclash.config.en_mode=redir-host",
            "set openclash.config.operation_mode=redir-host",
            "set openclash.config.enable_redirect_dns=2",
            "set openclash.config.ipv6_enable=1",
            "set openclash.config.router_self_proxy=0",
            "set openclash.config.intranet_allowed=0",
            "set openclash.config.geodata_loader=0",
            "set openclash.config.enable_meta_sniffer=1",
            "set openclash.config.enable_meta_sniffer_pure_ip=1",
            "set openclash.config.skip_proxy_address=1",
            "set openclash.config.geo_update_day_time=2",
            "set openclash.config.geoip_update_day_time=3",
            "set openclash.config.geosite_update_day_time=4",
            "set openclash.config.chnr_update_day_time=5",
            "commit openclash",
        ):
            self.assertIn(line, success.stdout)

        failure = apply("openclash.config.en_mode=redir-host")
        self.assertNotEqual(failure.returncode, 0)
        self.assertNotIn("commit openclash", failure.stdout)

        # No-op when sysupgrade backup is present.
        backup.touch()
        preserved = apply()
        self.assertEqual(preserved.returncode, 0, preserved.stderr)
        self.assertEqual(preserved.stdout, "")

    def test_openclash_custom_overwrite(self):
        overwrite = Path("files/etc/openclash/custom/openclash_custom_overwrite.sh")
        self.assertTrue(os.access(overwrite, os.X_OK))
        helper_dir = self.tmp / "openclash"
        helper_dir.mkdir()
        (helper_dir / "ruby.sh").write_text('ruby_delete() { printf "%s|%s|%s\\n" "$1" "$2" "$3"; }\n')
        (helper_dir / "log.sh").write_text("LOG_TIP() { :; }\n")
        script = overwrite.read_text().replace("/usr/share/openclash", str(helper_dir))
        res = subprocess.run(["sh", "-c", script, "overwrite", "/tmp/config.yaml"],
                             capture_output=True, text=True, check=True)
        self.assertEqual(res.stdout.splitlines(), ["/tmp/config.yaml||ntp"])

    def test_packet_steering(self):
        rxq = self.tmp / "sys/class/net/eth0/queues/rx-0"
        rxq.mkdir(parents=True)
        (rxq / "rps_cpus").write_text("1\n")
        (rxq / "rps_flow_cnt").write_text("0\n")
        affinity = self.tmp / "proc/irq/68/smp_affinity_list"
        affinity.parent.mkdir(parents=True)
        affinity.write_text("0-3\n")
        (self.tmp / "proc/interrupts").write_text(" 68: 10 0 0 0 GICv3 59 Level eth0\n")
        mocks = """
uci() { echo "${FLOWS-4096}"; }
logger() { echo "$*" >&2; }
"""
        script = mocks + Path("files/usr/libexec/platform/packet-steering.sh").read_text().replace(
            "/sys/class/net", str(self.tmp / "sys/class/net")
        ).replace("/proc/", str(self.tmp / "proc") + "/")

        def run(mode="1", **env):
            return subprocess.run(["sh", "-c", script, "test", mode], env=env,
                                  capture_output=True, text=True, check=True)

        run()
        self.assertEqual(affinity.read_text().strip(), "3")
        self.assertEqual((rxq / "rps_cpus").read_text().strip(), "6")
        self.assertEqual((rxq / "rps_flow_cnt").read_text().strip(), "4096")

        for flows, expected in (("0", "0"), ("", "0"), ("bad", "0"), ("2048", "2048")):
            run(FLOWS=flows)
            self.assertEqual((rxq / "rps_flow_cnt").read_text().strip(), expected)
            self.assertEqual((rxq / "rps_cpus").read_text().strip(), "6")

        run("0")
        self.assertEqual((rxq / "rps_cpus").read_text().strip(), "0")
        self.assertEqual((rxq / "rps_flow_cnt").read_text().strip(), "0")
        self.assertEqual(affinity.read_text().strip(), "3")

        interrupts = self.tmp / "proc/interrupts"
        interrupts.write_text(" 68: 0 0 0 0 GICv3 60 Level eth0-phy\n")
        affinity.write_text("0-3\n")
        run()
        self.assertEqual(affinity.read_text().strip(), "0-3")
        new_irq = self.tmp / "proc/irq/72/smp_affinity_list"
        new_irq.parent.mkdir(parents=True)
        new_irq.write_text("0-3\n")
        interrupts.write_text(interrupts.read_text() + " 72: 0 1 2 3 GICv3 59 Level eth0\n")
        run()
        self.assertEqual(new_irq.read_text().strip(), "3")

    def run_expand(self, *, disk_size="60000000", root_start="163840", root_size=str(ROOT_MIB * 2048),
                   board="panther,x2", table="gpt", boot_start=32768, boot_size=131072,
                   root="mmcblk1p2", extra_part=False, command_fail="", grow_kernel=True):
        tools = self.tmp / "tools"
        tools.mkdir(exist_ok=True)
        for tool in ("awk", "cat"):
            p = tools / tool
            if not p.exists():
                p.symlink_to(shutil.which(tool))
        sys_root = self.tmp / "sys/class/block"
        disk = sys_root / "mmcblk1"
        p1 = disk / "mmcblk1p1"
        p2 = disk / "mmcblk1p2"
        root_link = sys_root / "mmcblk1p2"
        for d in (disk, p1, p2):
            d.mkdir(parents=True, exist_ok=True)
        (disk / "size").write_text(f"{disk_size}\n")
        (p1 / "partition").write_text("1\n")
        (p2 / "partition").write_text("2\n")
        if extra_part:
            p3 = disk / "mmcblk1p3"
            p3.mkdir(exist_ok=True)
            (p3 / "partition").write_text("3\n")
        for part in (p1, p2):
            link = sys_root / part.name
            if not link.exists():
                link.symlink_to(part)
            (self.tmp / part.name).touch()
        (p1 / "start").write_text(str(boot_start))
        (p1 / "size").write_text(str(boot_size))
        (p2 / "dev").write_text("179:34")
        (p2 / "start").write_text(root_start)
        (p2 / "size").write_text(root_size)
        (self.tmp / "mountinfo").write_text("1 0 179:34 / / rw - ext4 /dev/root rw\n")
        (self.tmp / "board_name").write_text(board)
        script = Path("files/usr/sbin/expand-rootfs").read_text()
        mocks = f"""
id() {{ echo 0; }}
readlink() {{ echo /sys/devices/{root}; }}
blkid() {{ echo {table}; }}
df() {{
    if [[ -f "$TMP/resized" ]]; then
        echo "root $(( {int(disk_size) - int(root_start)} / 2 )) 10000"
    else
        echo "root 188000 10000"
    fi
}}
parted() {{
    echo parted >> "$LOG"
    [[ $FAIL != parted ]] || return 1
    if [[ {int(grow_kernel)} == 1 ]]; then
        echo $(( {int(disk_size)} - {int(root_start)} )) > "{root_link}/size"
    fi
}}
partx() {{ echo partx >> "$LOG"; }}
resize2fs() {{
    echo resize2fs >> "$LOG"
    [[ $FAIL != resize2fs ]] || return 1
    : > "$TMP/resized"
}}
"""
        body = mocks + script.replace("/sys/class/block", str(sys_root)).replace(
            "/proc/self/mountinfo", str(self.tmp / "mountinfo")
        ).replace("/tmp/sysinfo/board_name", str(self.tmp / "board_name")).replace(
            "disk=/dev/", f"disk={self.tmp}/"
        ).replace("-b ", "-f ")
        log = self.tmp / "expand.log"
        if log.exists():
            log.unlink()
        resized = self.tmp / "resized"
        if resized.exists():
            resized.unlink()
        return subprocess.run(
            ["/bin/bash", "-c", body],
            capture_output=True, text=True,
            env={"PATH": str(tools), "LOG": str(log), "TMP": str(self.tmp), "FAIL": command_fail},
        )

    def test_unsafe_layout_never_writes(self):
        for args in (dict(table="dos"), dict(root="sda2"), dict(root="mmcblk1p1"),
                     dict(boot_start=64), dict(boot_size=64), dict(root_start="4096"),
                     dict(root_start="262144")):
            with self.subTest(args=args):
                result = self.run_expand(**args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.tmp / "expand.log").exists())

    def test_expand_rootfs(self):
        ok = self.run_expand()
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("Root filesystem: 188000 ->", ok.stdout)

        expanded = self.run_expand(root_size="59836127")
        self.assertEqual(expanded.returncode, 0, expanded.stderr)
        self.assertEqual((self.tmp / "expand.log").read_text(), "resize2fs\n")

        wrong_board = self.run_expand(board="unsupported,board")
        self.assertNotEqual(wrong_board.returncode, 0)
        self.assertIn("Unsupported board", wrong_board.stderr)

        extra = self.run_expand(extra_part=True)
        self.assertNotEqual(extra.returncode, 0)
        self.assertIn("Extra partition", extra.stderr)
        shutil.rmtree(self.tmp / "sys/class/block/mmcblk1/mmcblk1p3")

        stale = self.run_expand(grow_kernel=False)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("Partition size not updated", stale.stderr)

        for cmd in ("parted", "resize2fs"):
            res = self.run_expand(command_fail=cmd)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("resize failed", res.stderr)
            self.assertNotIn("Root filesystem:", res.stdout)


if __name__ == "__main__":
    unittest.main()
