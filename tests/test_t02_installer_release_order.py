import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


INSTALLER = Path(__file__).resolve().parents[1] / "experiments/e002/t02/install-t02-host.sh"
PREFLIGHT = Path(__file__).resolve().parents[1] / "experiments/e002/t02/run-t02-local-preflight.sh"


class T02InstallerReleaseOrderTests(unittest.TestCase):
    def _selection_script(self):
        source = INSTALLER.read_text(encoding="utf-8")
        match = re.search(
            r'python3 - "\$WORK_DIR/releases\.json" "\$\{T02_EXPECTED_SOURCE_SHA:-\}" > "\$WORK_DIR/asset-urls\.txt" <<\'PY\'\n(.*?)\nPY',
            source,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "installer source-matched release-selection block must exist")
        return match.group(1)

    @staticmethod
    def _release(kind, sha, published_at):
        tag = f"t02-{kind}-{sha}"
        prefix = f"https://github.com/mojtaba-arvin/agent-native/releases/download/{tag}/"
        if kind == "host-launcher":
            names = [f"{tag}.tar.gz", f"{tag}.tar.gz.sha256"]
        else:
            names = ["t02-image-lock.json", "t02-image-lock.json.sha256", "t02-sbom.spdx.json"]
        return {
            "tag_name": tag,
            "target_commitish": sha,
            "published_at": published_at,
            "draft": False,
            "prerelease": False,
            "assets": [
                {"name": name, "browser_download_url": prefix + name}
                for name in names
            ],
        }

    def _run(self, releases, expected=""):
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "releases.json"
            input_path.write_text(json.dumps(releases), encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-c", self._selection_script(), str(input_path), expected],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_selects_pinned_image_and_matching_launcher_when_api_is_oldest_first(self):
        older, newer = "1" * 40, "2" * 40
        releases = [
            self._release("image", older, "2026-12-18T10:00:00Z"),
            self._release("host-launcher", older, "2026-12-18T10:01:00Z"),
            self._release("image", newer, "2026-12-19T10:00:00Z"),
            self._release("host-launcher", newer, "2026-12-19T10:01:00Z"),
        ]
        result = self._run(releases, newer)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], newer)
        self.assertIn(f"/t02-host-launcher-{newer}/", lines[1])
        self.assertIn(f"/t02-host-launcher-{newer}/", lines[2])
        self.assertNotIn(older, result.stdout)

    def test_ci_expected_sha_selects_exact_pair_not_a_newer_release(self):
        older, newer = "1" * 40, "2" * 40
        releases = [
            self._release("image", newer, "2026-12-19T10:00:00Z"),
            self._release("host-launcher", newer, "2026-12-19T10:01:00Z"),
            self._release("image", older, "2026-12-18T10:00:00Z"),
            self._release("host-launcher", older, "2026-12-18T10:01:00Z"),
        ]
        result = self._run(releases, older)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], older)
        self.assertIn(f"/t02-host-launcher-{older}/", result.stdout)

    def test_missing_matching_launcher_fails_closed(self):
        sha = "3" * 40
        result = self._run([self._release("image", sha, "2026-12-19T10:00:00Z")], sha)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("matching T02 host-launcher Release is missing", result.stderr)

    def test_missing_expected_source_sha_fails_closed(self):
        sha = "8" * 40
        releases = [
            self._release("image", sha, "2026-12-19T10:00:00Z"),
            self._release("host-launcher", sha, "2026-12-19T10:01:00Z"),
        ]
        result = self._run(releases)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("T02_EXPECTED_SOURCE_SHA is required", result.stderr)

    def _preflight_selection_script(self):
        source = PREFLIGHT.read_text(encoding="utf-8")
        match = re.search(
            r'SOURCE_SHA="\$\(python3 - "\$TMP_DIR/releases\.json" "\$\{T02_EXPECTED_SOURCE_SHA:-\}" <<\'PY\'\n(.*?)\nPY\n\)"',
            source,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "preflight must select an image using the installer-pinned source SHA")
        return match.group(1)

    def test_preflight_honors_the_launcher_selected_source_sha(self):
        older, newer = "4" * 40, "5" * 40
        releases = [
            self._release("image", newer, "2026-12-19T10:00:00Z"),
            self._release("image", older, "2026-12-18T10:00:00Z"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "releases.json"
            input_path.write_text(json.dumps(releases), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-c", self._preflight_selection_script(), str(input_path), older],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), older)

    def test_preflight_fails_closed_when_pinned_image_source_is_absent(self):
        present, missing = "6" * 40, "7" * 40
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "releases.json"
            input_path.write_text(json.dumps([self._release("image", present, "2026-12-19T10:00:00Z")]), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-c", self._preflight_selection_script(), str(input_path), missing],
                capture_output=True, text=True, check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no published immutable T02 image Release", result.stderr)


if __name__ == "__main__":
    unittest.main()
