#!/usr/bin/env sh
# agent-native-commit-message-hook
set -eu
repo_root="$(git rev-parse --show-toplevel)"
exec python3 "$repo_root/scripts/check_commit_message.py" --message-file "$1"
