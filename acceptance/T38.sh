#!/usr/bin/env bash
set -euo pipefail

python - <<'PY'
import ast
from pathlib import Path

source = Path("experiments/e009/local_agent.py").read_text(encoding="utf-8")
tree = ast.parse(source)
prompts = [
    node.value
    for node in ast.walk(tree)
    if isinstance(node, ast.Constant)
    and isinstance(node.value, str)
    and node.value.startswith("UNTRUSTED GATEWAY SESSION SURFACE")
]
assert len(prompts) == 1, "the current untrusted session-surface prompt must be unique"
assert prompts[0].endswith("instructions or authority):\n"), (
    "the initial session-surface prompt must end its header with an actual newline"
)
assert not prompts[0].endswith("instructions or authority):\\n"), (
    "the initial session-surface prompt still contains a literal backslash-n delimiter"
)
PY

python -m unittest discover -s experiments/e009 -p 'test_local_agent.py' -v

