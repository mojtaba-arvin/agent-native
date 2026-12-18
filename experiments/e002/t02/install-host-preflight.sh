#!/usr/bin/env bash
# Download, verify, and run the latest complete T02 controlled-host preflight bundle.
set -Eeuo pipefail
umask 077

REPOSITORY="mojtaba-arvin/agent-native"
RELEASES_API="https://api.github.com/repos/$REPOSITORY/releases?per_page=100"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/t02-host-launcher.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for utility in curl python3 sha256sum tar grep; do
  command -v "$utility" >/dev/null 2>&1 || { printf 'ERROR: required installer utility missing: %s\n' "$utility" >&2; exit 2; }
done

curl -fsSL --retry 3 --retry-delay 1 --connect-timeout 15 --max-time 120 \
  -H 'Accept: application/vnd.github+json' \
  "$RELEASES_API" -o "$WORK_DIR/releases.json"

python3 - "$WORK_DIR/releases.json" > "$WORK_DIR/asset-urls.txt" <<'PY'
import json
import re
import sys

releases = json.load(open(sys.argv[1], encoding="utf-8"))
for release in releases:
    tag = release.get("tag_name", "")
    match = re.fullmatch(r"t02-host-launcher-([0-9a-f]{40})", tag)
    if not match or release.get("draft") or release.get("prerelease"):
        continue
    sha = match.group(1)
    archive_name = f"t02-host-launcher-{sha}.tar.gz"
    checksum_name = archive_name + ".sha256"
    assets = {asset.get("name"): asset for asset in release.get("assets", [])}
    archive = assets.get(archive_name)
    checksum = assets.get(checksum_name)
    if not archive or not checksum:
        continue
    expected_prefix = f"https://github.com/mojtaba-arvin/agent-native/releases/download/{tag}/"
    if archive.get("browser_download_url") != expected_prefix + archive_name:
        continue
    if checksum.get("browser_download_url") != expected_prefix + checksum_name:
        continue
    print(archive["browser_download_url"])
    print(checksum["browser_download_url"])
    break
else:
    raise SystemExit("ERROR: no complete published T02 host launcher release was found")
PY

ARCHIVE_URL="$(sed -n '1p' "$WORK_DIR/asset-urls.txt")"
CHECKSUM_URL="$(sed -n '2p' "$WORK_DIR/asset-urls.txt")"
[[ "$ARCHIVE_URL" == https://github.com/mojtaba-arvin/agent-native/releases/download/* ]] || { echo "ERROR: invalid launcher archive URL" >&2; exit 2; }
[[ "$CHECKSUM_URL" == https://github.com/mojtaba-arvin/agent-native/releases/download/* ]] || { echo "ERROR: invalid launcher checksum URL" >&2; exit 2; }

ARCHIVE_NAME="${ARCHIVE_URL##*/}"
curl -fsSL --retry 3 --retry-delay 1 --connect-timeout 15 --max-time 300 "$ARCHIVE_URL" -o "$WORK_DIR/$ARCHIVE_NAME"
curl -fsSL --retry 3 --retry-delay 1 --connect-timeout 15 --max-time 120 "$CHECKSUM_URL" -o "$WORK_DIR/$ARCHIVE_NAME.sha256"
(cd "$WORK_DIR" && sha256sum -c "$ARCHIVE_NAME.sha256")

tar -tzf "$WORK_DIR/$ARCHIVE_NAME" > "$WORK_DIR/archive-files.txt"
for required in run-t02-local-preflight.sh probe-t02-host.sh compare_volume_mounts.py publish-preflight-evidence.py run-t02-external.sh run-t02-measured.sh run-t02-complete.sh publish-measured-evidence.py; do
  grep -Fxq "./$required" "$WORK_DIR/archive-files.txt" || { printf 'ERROR: verified launcher archive is incomplete: %s\n' "$required" >&2; exit 2; }
done

mkdir -m 700 "$WORK_DIR/payload"
tar -xzf "$WORK_DIR/$ARCHIVE_NAME" -C "$WORK_DIR/payload"
exec bash "$WORK_DIR/payload/run-t02-local-preflight.sh" "$@"
