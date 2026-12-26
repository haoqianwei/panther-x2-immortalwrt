import io
import os
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts import image
from scripts.configure import configure


def load_modules_copy_tree():
    """Import scripts/modules.py without requiring dissect in the host Python."""
    dissect = types.ModuleType('dissect')
    dissect_btrfs = types.ModuleType('dissect.btrfs')
    dissect_btrfs.Btrfs = object
    dissect_util = types.ModuleType('dissect.util')
    dissect_stream = types.ModuleType('dissect.util.stream')
    dissect_stream.RangeStream = object
    fake_mods = {
        'dissect': dissect,
        'dissect.btrfs': dissect_btrfs,
        'dissect.util': dissect_util,
        'dissect.util.stream': dissect_stream,
        'image': image,
    }
    sys.modules.pop('scripts.modules', None)
    with patch.dict(sys.modules, fake_mods):
        from scripts import modules
        return modules.copy_tree


class FakeEntry:
    def __init__(self, *, children=None, data=None, size=None, link=None):
        self._children = children
        self._data = data
        self.size = len(data) if data is not None and size is None else size
        self.link = link

    def is_dir(self):
        return self._children is not None

    def is_symlink(self):
        return self.link is not None

    def is_file(self):
        return self._data is not None

    def iterdir(self):
        return list(self._children.items())

    def open(self):
        return io.BytesIO(self._data)


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = Path(tmp.name)

    def test_lan(self):
        configure(self.tree, '192.168.31.3', '192.168.31.1')
        init = (self.tree / 'files/etc/uci-defaults/zz-panther-init').read_text()
        for key in ('ipaddr=192.168.31.3', 'gateway=192.168.31.1', 'dhcp.lan.ignore=1',
                    'steering_flows=4096', 'flow_offloading=0', 'masq=1'):
            self.assertIn(key, init)
        self.assertNotIn('__LAN_', init)
        for rel in (
            'files/etc/sysctl.d/99-panther.conf',
            'files/usr/libexec/platform/packet-steering.sh',
            'files/etc/uci-defaults/zz-panther-openclash',
            'files/etc/openclash/custom/openclash_custom_overwrite.sh',
        ):
            self.assertTrue((self.tree / rel).is_file())

    def test_invalid_lan(self):
        for ip in ('192.168.1.1', '192.168.1.255', '192.168.2.3', 'bad'):
            with self.assertRaises(ValueError):
                configure(self.tree, ip, '192.168.1.1')

    def test_panther_init(self):
        configure(self.tree, '192.168.1.250', '192.168.1.1')
        fake_uci = self.tree / 'uci'
        fake_uci.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
    '-q show firewall') echo "firewall.@zone[2].name='lan'" ;;
    '-q get firewall.@zone[2]') echo zone ;;
    '-q show network') echo "network.@device[0].name='br-lan'" ;;
    '-q get network.globals.ula_prefix') echo "fd00::/48" ;;
    'commit firewall') [ "$FAIL" != "firewall" ] ;;
    'commit network') exit "$FAIL" ;;
esac
""")
        fake_uci.chmod(0o755)
        initd = self.tree / 'init.d'
        initd.mkdir()
        odhcpd = initd / 'odhcpd'
        odhcpd.write_text('#!/bin/sh\necho "odhcpd $*" >> "$SVC_LOG"\n')
        odhcpd.chmod(0o755)

        init_script = (self.tree / 'files/etc/uci-defaults/zz-panther-init').read_text().replace(
            '/etc/init.d/', f'{initd}/'
        )
        log = self.tree / 'uci.log'
        svc_log = self.tree / 'svc.log'

        for fail in ('0', '1', 'firewall'):
            log.write_text('')
            svc_log.write_text('')
            res = subprocess.run(
                ['sh', '-c', init_script],
                env=dict(os.environ, PATH=f'{self.tree}:/usr/bin:/bin',
                         LOG=str(log), SVC_LOG=str(svc_log), FAIL=fail),
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, int(fail != '0'), res.stderr)
            recorded = log.read_text()
            self.assertIn('set system.@system[0].hostname=Panther-X2', recorded)
            self.assertIn('delete network.@device[0]', recorded)
            self.assertIn('set network.globals.packet_steering=1', recorded)
            self.assertIn('set network.globals.steering_flows=4096', recorded)
            self.assertIn('delete network.globals.ula_prefix', recorded)
            self.assertIn('set dhcp.@dnsmasq[0].dns_redirect=0', recorded)
            self.assertIn('set firewall.@zone[2].masq=1', recorded)
            if fail == 'firewall':
                self.assertNotIn('commit network', recorded)
                self.assertEqual(svc_log.read_text(), '')
            if fail == '0':
                self.assertEqual(svc_log.read_text().splitlines(), ['odhcpd disable'])

    def test_openclash_defaults(self):
        # As in /etc/init.d/boot, source defaults in a subshell and use its exit status.
        oc_cfg = self.tree / 'openclash'
        oc_script = Path('files/etc/uci-defaults/zz-panther-openclash').read_text().replace(
            '/etc/config/openclash', str(oc_cfg)
        )
        script = f"""
            fail=$1
            uci() {{
                echo "$@"
                [ "$2" != "$fail" ]
            }}
            {oc_script}
        """

        def apply(fail=''):
            return subprocess.run(['sh', '-c', script, 'boot', fail],
                                  capture_output=True, text=True)

        # No-op when /etc/config/openclash is absent.
        absent = apply()
        self.assertEqual(absent.returncode, 0, absent.stderr)
        self.assertEqual(absent.stdout, '')

        oc_cfg.touch()
        success = apply()
        self.assertEqual(success.returncode, 0, success.stderr)
        for line in (
            'set openclash.config.en_mode=redir-host',
            'set openclash.config.operation_mode=redir-host',
            'set openclash.config.enable_redirect_dns=2',
            'set openclash.config.router_self_proxy=0',
            'set openclash.config.intranet_allowed=0',
            'set openclash.config.geodata_loader=0',
            'set openclash.config.geo_update_day_time=2',
            'set openclash.config.geoip_update_day_time=3',
            'set openclash.config.geosite_update_day_time=4',
            'set openclash.config.chnr_update_day_time=5',
            'commit openclash',
        ):
            self.assertIn(line, success.stdout)

        failure = apply('openclash.config.en_mode=redir-host')
        self.assertNotEqual(failure.returncode, 0)
        self.assertNotIn('commit openclash', failure.stdout)

    def test_openclash_custom_overwrite(self):
        overwrite = Path('files/etc/openclash/custom/openclash_custom_overwrite.sh')
        self.assertTrue(os.access(overwrite, os.X_OK))
        helper_dir = self.tree / 'openclash'
        helper_dir.mkdir()
        (helper_dir / 'ruby.sh').write_text('ruby_delete() { printf "%s|%s|%s\\n" "$1" "$2" "$3"; }\n')
        (helper_dir / 'log.sh').write_text('LOG_TIP() { :; }\n')
        script = overwrite.read_text().replace('/usr/share/openclash', str(helper_dir))
        res = subprocess.run(['sh', '-c', script, 'overwrite', '/tmp/config.yaml'],
                             capture_output=True, text=True, check=True)
        self.assertEqual(res.stdout.splitlines(), ['/tmp/config.yaml||ntp'])

    def test_packet_steering(self):
        rxq = self.tree / 'sys/class/net/eth0/queues/rx-0'
        rxq.mkdir(parents=True)
        (rxq / 'rps_cpus').write_text('1\n')
        (rxq / 'rps_flow_cnt').write_text('0\n')
        affinity = self.tree / 'proc/irq/68/smp_affinity_list'
        affinity.parent.mkdir(parents=True)
        affinity.write_text('0-3\n')
        (self.tree / 'proc/interrupts').write_text(' 68: 10 0 0 0 GICv3 59 Level eth0\n')
        mocks = """
uci() { echo "${FLOWS-4096}"; }
logger() { echo "$*" >&2; }
"""
        script = mocks + Path('files/usr/libexec/platform/packet-steering.sh').read_text().replace(
            '/sys/class/net', str(self.tree / 'sys/class/net')
        ).replace('/proc/', str(self.tree / 'proc') + '/')

        def run(mode='1', **env):
            return subprocess.run(['sh', '-c', script, 'test', mode], env=env,
                                  capture_output=True, text=True, check=True)

        run()
        self.assertEqual(affinity.read_text().strip(), '3')
        self.assertEqual((rxq / 'rps_cpus').read_text().strip(), '6')
        self.assertEqual((rxq / 'rps_flow_cnt').read_text().strip(), '4096')

        for flows, expected in (('0', '0'), ('', '0'), ('bad', '0'), ('2048', '2048')):
            run(FLOWS=flows)
            self.assertEqual((rxq / 'rps_flow_cnt').read_text().strip(), expected)
            self.assertEqual((rxq / 'rps_cpus').read_text().strip(), '6')

        run('0')
        self.assertEqual((rxq / 'rps_cpus').read_text().strip(), '0')
        self.assertEqual((rxq / 'rps_flow_cnt').read_text().strip(), '0')
        self.assertEqual(affinity.read_text().strip(), '3')

        interrupts = self.tree / 'proc/interrupts'
        interrupts.write_text(' 68: 0 0 0 0 GICv3 60 Level eth0-phy\n')
        affinity.write_text('0-3\n')
        run()
        self.assertEqual(affinity.read_text().strip(), '0-3')
        new_irq = self.tree / 'proc/irq/72/smp_affinity_list'
        new_irq.parent.mkdir(parents=True)
        new_irq.write_text('0-3\n')
        interrupts.write_text(interrupts.read_text() + ' 72: 0 1 2 3 GICv3 59 Level eth0\n')
        run()
        self.assertEqual(new_irq.read_text().strip(), '3')

    def test_modules_copy_tree(self):
        copy_tree = load_modules_copy_tree()

        def pack_tree(root):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode='w') as tar:
                copy_tree(root, Path('.'), tar)
            buf.seek(0)
            with tarfile.open(fileobj=buf, mode='r') as tar:
                return {m.name: (m.type, m.linkname, tar.extractfile(m).read() if m.isfile() else None)
                        for m in tar.getmembers()}

        valid = FakeEntry(children={
            '.': FakeEntry(children={}),
            '..': FakeEntry(children={}),
            'tun.ko': FakeEntry(data=b'\x7fELFmodule'),
            'modules.dep': FakeEntry(data=b'tun.ko:\n'),
            'alias.ko': FakeEntry(link='tun.ko'),
            'sub': FakeEntry(children={'bbr.ko': FakeEntry(data=b'\x7fELFbbr')}),
        })
        packed = pack_tree(valid)
        self.assertEqual(packed['tun.ko'][2], b'\x7fELFmodule')
        self.assertEqual(packed['sub/bbr.ko'][2], b'\x7fELFbbr')
        self.assertEqual(packed['alias.ko'][0], tarfile.SYMTYPE)
        self.assertEqual(packed['alias.ko'][1], 'tun.ko')

        for bad in (
            FakeEntry(children={'bad.ko': FakeEntry(data=b'not-elf')}),
            FakeEntry(children={'short.ko': FakeEntry(data=b'\x7fELF', size=99)}),
            FakeEntry(children={'escape': FakeEntry(link='../etc/passwd')}),
            FakeEntry(children={'abs': FakeEntry(link='/etc/passwd')}),
            FakeEntry(children={'bad/name.ko': FakeEntry(data=b'\x7fELF')}),
            FakeEntry(children={'device': FakeEntry()}),
        ):
            with self.assertRaises(ValueError):
                pack_tree(bad)

    def test_sysupgrade_wrapper(self):
        pack_text = Path('scripts/pack.sh').read_text()
        wrapper = pack_text.split("cat > sbin/sysupgrade <<'EOF'\n", 1)[1].split('\nEOF\n', 1)[0]
        stock = self.tree / 'sysupgrade-stock'
        stock.write_text('#!/bin/sh\necho "stock:$*"\n')
        stock.chmod(0o755)
        script = self.tree / 'sysupgrade'
        script.write_text(wrapper.replace('/sbin/sysupgrade-stock', str(stock)))
        script.chmod(0o755)

        for allowed in (['-b', '/tmp/a.tar.gz'], ['-v', '-b', '/tmp/a.tar.gz'],
                        ['--list-backup'], ['-r', '/tmp/a.tar.gz']):
            res = subprocess.run([str(script), *allowed], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.strip(), 'stock:' + ' '.join(allowed))

        for blocked in (['/tmp/fw.bin'], ['-n', '/tmp/fw.bin'], ['--force', '/tmp/fw.bin']):
            res = subprocess.run([str(script), *blocked], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn('Panther X2 TF image', res.stderr)

    def test_assembly(self):
        # Reduce sparse disk sizes for CI while preserving GPT and superblock offsets.
        start = 17 << 20
        end = start + (1 << 20)
        size = end + 4096
        with patch.multiple(image, BOOT_END=start, ROOT=start, END=end, SIZE=size):
            self.exercise_image(start, end, size)

    def exercise_image(self, start, end, size):
        donor, root, result = [self.tree / s for s in ('base', 'root', 'image')]
        old, new = uuid.uuid4(), uuid.uuid4()

        def superblock(f, offset, fsid):
            f.seek(offset + 65536 + 32)
            f.write(fsid.bytes + bytes(16) + b'_BHRfS_M')

        with donor.open('wb') as f:
            for off in (512, size - 512):
                f.seek(off)
                f.write(b'EFI PART')
            f.seek(1056)
            f.write(image.struct.pack('<QQ', 32768, start // 512 - 1))
            f.seek(1184)
            f.write(image.struct.pack('<QQ', start // 512, end // 512 - 1))
            f.seek(16 << 20)
            f.write(image.ENV + str(old).encode() + b'\nrootfstype=btrfs\n')
            f.seek(start)
            f.write(b'old-root')
            superblock(f, start, old)
            f.truncate(size)
        with root.open('wb') as f:
            superblock(f, 0, new)
            f.truncate(end - start)
        image.assemble(donor, root, result)
        self.assertEqual(image.inspect(result)[0], new)
        self.assertEqual(image.inspect(donor)[0], old)
        with result.open('rb') as f:
            f.seek(start)
            self.assertEqual(f.read(end - start), root.read_bytes())
        with self.assertRaises(FileExistsError):
            image.assemble(donor, root, result)
        with donor.open('r+b') as f:
            f.seek(16 << 20)
            f.write(b'wrong board')
        with self.assertRaises(ValueError):
            image.inspect(donor)
