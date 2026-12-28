#!/usr/bin/env python3
"""Exercise the one-curl T02 installer against a deterministic local fixture."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
INSTALLER = ROOT / "install-t02-host.sh"
SHA = "a" * 40
ARCHIVE_NAME = f"t02-host-launcher-{SHA}.tar.gz"
FILES = (
    "run-t02-local-preflight.sh",
    "probe-t02-host.sh",
    "compare_volume_mounts.py",
    "publish-preflight-evidence.py",
    "run-t02-external.sh",
    "run-t02-measured.sh",
    "run-t02-complete.sh",
    "publish-measured-evidence.py",
    "failure_assertions.py",
    "failure-assertions.json",
)


class OneCurlInstallerTests(unittest.TestCase):
    def _case(self, include_helper: bool, include_complete: bool = True, unsafe: bool = False) -> tuple[subprocess.CompletedProcess[str], Path]:
        temp = tempfile.TemporaryDirectory(prefix="t02-installer-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        fixtures = root / "fixtures"
        fixtures.mkdir()
        payload = root / "payload"
        payload.mkdir()
        selected = tuple(name for name in FILES if (include_helper or name != "compare_volume_mounts.py") and (include_complete or name != "run-t02-complete.sh"))
        for name in selected:
            (payload / name).write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        archive = fixtures / ARCHIVE_NAME
        with tarfile.open(archive, "w:gz") as bundle:
            for name in selected:
                bundle.add(payload / name, arcname="./" + name)
            if unsafe:
                import io
                info = tarfile.TarInfo("../outside.txt")
                info.size = 7
                bundle.addfile(info, io.BytesIO(b"escape!"))
        checksum = fixtures / (ARCHIVE_NAME + ".sha256")
        checksum.write_text(
            hashlib.sha256(archive.read_bytes()).hexdigest() + "  " + ARCHIVE_NAME + "\n",
            encoding="ascii",
        )
        image_tag = "t02-image-" + SHA
        image_prefix = f"https://github.com/mojtaba-arvin/agent-native/releases/download/{image_tag}/"
        image_release = {
            "tag_name": image_tag,
            "draft": False,
            "prerelease": False,
            "target_commitish": SHA,
            "published_at": "2026-12-19T10:00:00Z",
            "assets": [
                {"name": "t02-image-lock.json", "browser_download_url": image_prefix + "t02-image-lock.json"},
                {"name": "t02-image-lock.json.sha256", "browser_download_url": image_prefix + "t02-image-lock.json.sha256"},
                {"name": "t02-sbom.spdx.json", "browser_download_url": image_prefix + "t02-sbom.spdx.json"},
            ],
        }
        tag = "t02-host-launcher-" + SHA
        releases = [
            image_release,
            {
                "tag_name": tag,
                "draft": False,
                "prerelease": False,
                "target_commitish": SHA,
                "published_at": "2026-12-19T10:01:00Z",
                "assets": [
                    {"name": ARCHIVE_NAME, "browser_download_url": f"https://github.com/mojtaba-arvin/agent-native/releases/download/{tag}/{ARCHIVE_NAME}"},
                    {"name": ARCHIVE_NAME + ".sha256", "browser_download_url": f"https://github.com/mojtaba-arvin/agent-native/releases/download/{tag}/{ARCHIVE_NAME}.sha256"},
                ],
            },
        ]
        releases_file = fixtures / "releases.json"
        releases_file.write_text(json.dumps(releases), encoding="utf-8")
        fakebin = root / "bin"
        fakebin.mkdir()
        fake_curl = fakebin / "curl"
        fake_curl.write_text("""#!/usr/bin/env python3
import os, shutil, sys
args = sys.argv[1:]
out = args[args.index("-o") + 1]
url = next(arg for arg in args if arg.startswith("https://"))
if "api.github.com" in url:
    source = os.environ["T02_FIXTURE_RELEASES"]
elif url.endswith(".sha256"):
    source = os.environ["T02_FIXTURE_CHECKSUM"]
else:
    source = os.environ["T02_FIXTURE_ARCHIVE"]
shutil.copyfile(source, out)
""", encoding="utf-8")
        fake_curl.chmod(0o755)
        fake_bash = fakebin / "bash"
        fake_bash.write_text("""#!/bin/sh
printf '%s\\n' "$@" > "$T02_LAUNCHER_CALLED"
""", encoding="utf-8")
        fake_bash.chmod(0o755)
        called = root / "launcher-called.txt"
        env = os.environ.copy()
        env.update({
            "PATH": str(fakebin) + os.pathsep + env["PATH"],
            "T02_FIXTURE_RELEASES": str(releases_file),
            "T02_FIXTURE_ARCHIVE": str(archive),
            "T02_FIXTURE_CHECKSUM": str(checksum),
            "T02_LAUNCHER_CALLED": str(called),
            "T02_EXPECTED_SOURCE_SHA": SHA,
        })
        result = subprocess.run(
            ["/bin/bash", str(INSTALLER)], env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=30,
        )
        return result, called

    def test_verified_complete_release_is_extracted_and_launched(self) -> None:
        result, called = self._case(include_helper=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(called.is_file())
        self.assertIn("run-t02-complete.sh", called.read_text(encoding="utf-8"))
        self.assertNotIn("run-t02-local-preflight.sh", called.read_text(encoding="utf-8"))

    def test_archive_path_traversal_fails_before_extraction_or_launch(self) -> None:
        result, called = self._case(include_helper=True, unsafe=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsafe path", result.stdout)
        self.assertFalse(called.exists())

    def test_archive_missing_runtime_helper_fails_before_launch(self) -> None:
        result, called = self._case(include_helper=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("compare_volume_mounts.py", result.stdout)
        self.assertFalse(called.exists())

    def test_archive_missing_complete_runner_fails_before_launch(self) -> None:
        result, called = self._case(include_helper=True, include_complete=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("run-t02-complete.sh", result.stdout)
        self.assertFalse(called.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
