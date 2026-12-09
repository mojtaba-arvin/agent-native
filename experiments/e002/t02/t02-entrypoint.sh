#!/usr/bin/env bash
set -euo pipefail
mode="${1:-help}"
if [[ "$#" -gt 0 ]]; then shift; fi
case "$mode" in
  candidate-rust) exec /opt/t02/bin/agent-native-e002-rust "$@" ;;
  candidate-go) exec /opt/t02/bin/agent-native-e002-go "$@" ;;
  runner) exec python3 /opt/t02/experiments/e002/t02/runner.py "$@" ;;
  postgres) exec /usr/local/bin/docker-entrypoint.sh postgres "$@" ;;
  openloop) exec /opt/t02/bin/t02-openloop "$@" ;;
  calibrate) exec python3 /opt/t02/experiments/e002/t02/calibrate-loadgen.py "$@" ;;
  host-probe) exec python3 /opt/t02/experiments/e002/t02/host-probe.py "$@" ;;
  prepare-preregistration) exec python3 /opt/t02/experiments/e002/t02/prepare-preregistration.py "$@" ;;
  help)
    echo "Usage: image {candidate-rust|candidate-go|runner|openloop|prepare-preregistration} [arguments]"
    exit 0
    ;;
  *) echo "unknown T02 image mode: $mode" >&2; exit 2 ;;
esac
