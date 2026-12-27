import hashlib
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


class ReleaseTests(unittest.TestCase):
    def test_release_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            tag = "v25.12.2-r42.1"
            emmc = f"panther-x2-{tag}-ext4-emmc.img"
            upgrade = f"panther-x2-{tag}-ext4-sysupgrade.tar"
            assets = {emmc: b"installation", upgrade: b"upgrade"}
            sums = out / "sha256sums.txt"
            with sums.open("w") as f:
                for name, payload in assets.items():
                    (out / name).write_bytes(payload)
                    f.write(f"{hashlib.sha256(payload).hexdigest()}  {name}\n")
            (out / "build-info.json").write_text(json.dumps(dict(
                tag=tag, kernel="6.12.103", openclash="0.48.002-r1", mihomo="v1.19.36",
                rootfs_mib=192, lan_ip="10.0.0.5", gateway="10.0.0.1",
            )))

            workflow = Path(".github/workflows/build.yml").read_text()
            publish = textwrap.dedent(workflow.split("working-directory: out")[1].split("run: |")[1])
            env = dict(
                TAG=tag,
                RUNNER_TEMP=tmp,
                GITHUB_SERVER_URL="https://github.com",
                GH_REPO="haoqianwei/panther-x2-immortalwrt",
                GITHUB_SHA="abc",
                GITHUB_RUN_ID="42",
                PATH=os.environ["PATH"],
            )

            def release():
                mock = (
                    'command -v sha256sum >/dev/null 2>&1 || sha256sum() { shasum -a 256 "$@"; }\n'
                    'gh() { printf "%s\\n" "$@" > args; }\n'
                )
                return subprocess.run(
                    ["bash", "-eo", "pipefail", "-c", mock + publish],
                    env=env, cwd=out, capture_output=True, text=True,
                )

            result = release()
            self.assertEqual(result.returncode, 0, result.stderr)
            args = (out / "args").read_text().splitlines()
            self.assertEqual(args[:args.index("--target")],
                             ["release", "create", tag, emmc, upgrade, sums.name])
            notes = Path(args[args.index("--notes-file") + 1]).read_text()
            for value in (tag, emmc, upgrade, "10.0.0.5", "10.0.0.1", "6.12.103",
                          "192 MiB", "OpenClash 0.48.002-r1", "预装 mihomo v1.19.36"):
                self.assertIn(value, notes)

            (out / "args").unlink()
            for name, payload in assets.items():
                (out / name).write_bytes(b"corrupt")
                self.assertNotEqual(release().returncode, 0)
                self.assertFalse((out / "args").exists())
                (out / name).write_bytes(payload)
            sums.write_text(sums.read_text().splitlines()[0] + "\n")
            self.assertNotEqual(release().returncode, 0)
            self.assertFalse((out / "args").exists())


if __name__ == "__main__":
    unittest.main()
