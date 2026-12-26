#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

python3 - <<'PY'
from pathlib import Path
import re
import sys

workflow_path = Path(".github/workflows/nightly-acceptance.yml")
if not workflow_path.is_file():
    raise SystemExit("T19 acceptance: nightly-acceptance workflow is missing")

workflow = workflow_path.read_text(encoding="utf-8")
required = {
    "daily schedule": 'cron: "17 3 * * *"',
    "all acceptance scripts": 'scripts=(acceptance/*.sh)',
    "complete first-parent history": "git rev-list --first-parent main",
    "job-summary pass list": '"## Nightly acceptance" >> "$GITHUB_STEP_SUMMARY"',
    "informational process-health metric": "This metric does not pause work or affect task/PR eligibility.",
}
if "git rev-list --first-parent -n 50 main" in workflow:
    raise SystemExit("T19 acceptance: nightly workflow still truncates the process-health history")

missing = [label for label, marker in required.items() if marker not in workflow]
if missing:
    raise SystemExit("T19 acceptance: nightly workflow is missing: " + ", ".join(missing))

process_health_markers = (
    '"## Process health" >> "$GITHUB_STEP_SUMMARY"',
    '"## Process health (informational)" >> "$GITHUB_STEP_SUMMARY"',
)
if not any(marker in workflow for marker in process_health_markers):
    raise SystemExit("T19 acceptance: nightly workflow is missing a recognized process-health summary heading")

# DECISIONS.json is the canonical decision registry on the current base
# (T22); it is explicitly permitted for kind:decision PRs. The ratio
# classifier now counts the research registry and archived governance snapshots but silently misses this
# root-level state file, undercounting process/state changes.
case = re.search(r'case "\$path" in(?P<body>.*?)\n\s*esac', workflow, re.S)
if case is None:
    raise SystemExit("T19 acceptance: docs/state path classifier is missing")
if "DECISIONS.json" not in case.group("body"):
    raise SystemExit(
        "T19 acceptance: docs/state ratio omits canonical root DECISIONS.json; "
        "T22 made this the permitted decision registry, so process health is undercounted"
    )

print("T19 acceptance: nightly acceptance and process-health contract is present.")
PY
