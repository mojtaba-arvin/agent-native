import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


INSTALLER = Path(__file__).resolve().parents[1] / "experiments/e002/t02/install-t02-host.sh"


class T02InstallerReleaseOrderTests(unittest.TestCase):
    def test_newest_complete_release_wins_when_api_is_oldest_first(self):
        source = INSTALLER.read_text(encoding="utf-8")
        match = re.search(
            r'python3 - "\$WORK_DIR/releases\.json" > "\$WORK_DIR/asset-urls\.txt" <<\'PY\'\n(.*?)\nPY',
            source,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "installer release-selection Python block must exist")
        script = match.group(1)
        older = "1" * 40
        newer = "2" * 40

        def release(sha, published_at):
            tag = f"t02-host-launcher-{sha}"
            prefix = f"https://github.com/mojtaba-arvin/agent-native/releases/download/{tag}/"
            archive = f"{tag}.tar.gz"
            return {
                "tag_name": tag,
                "target_commitish": sha,
                "published_at": published_at,
                "draft": False,
                "prerelease": False,
                "assets": [
                    {"name": archive, "browser_download_url": prefix + archive},
                    {"name": archive + ".sha256", "browser_download_url": prefix + archive + ".sha256"},
                ],
            }

        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "releases.json"
            input_path.write_text(
                json.dumps([release(older, "2026-12-18T10:00:00Z"), release(newer, "2026-12-19T10:00:00Z")]),
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, "-c", script, str(input_path)],
                check=True,
                capture_output=True,
                text=True,
            )
        self.assertIn(f"/t02-host-launcher-{newer}/", result.stdout)
        self.assertNotIn(f"/t02-host-launcher-{older}/", result.stdout)


if __name__ == "__main__":
    unittest.main()
