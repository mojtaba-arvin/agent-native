#!/usr/bin/env bash
set -euo pipefail

python3 -m py_compile scripts/package_install_smoke.py tests/test_package_install_smoke.py
python3 -m unittest tests.test_package_install_smoke -v
