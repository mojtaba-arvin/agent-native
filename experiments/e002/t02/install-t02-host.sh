#!/usr/bin/env bash
# Download, verify, and run the complete T02 controlled-host acceptance bundle.
set -Eeuo pipefail
umask 077

REPOSITORY="mojtaba-arvin/agent-native"
RELEASES_API="https://api.github.com/repos/$REPOSITORY/releases?per_page=100"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/t02-host-launcher.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for utility in curl python3 sha256sum tar grep sed; do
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
# GitHub’s releases API is not guaranteed to return newest-first.
# Sort explicitly so an older valid launcher cannot shadow the latest one.
releases.sort(key=lambda release: release.get("published_at") or release.get("created_at") or "", reverse=True)
for release in releases:
    tag = release.get("tag_name", "")
    match = re.fullmatch(r"t02-host-launcher-([0-9a-f]{40})", tag)
    if not match or release.get("draft") or release.get("prerelease"):
        continue
    sha = match.group(1)
    if release.get("target_commitish") != sha:
        continue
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

python3 - "$WORK_DIR/$ARCHIVE_NAME" <<'PY'
import sys
import tarfile
from pathlib import PurePosixPath

required = {
    "run-t02-local-preflight.sh",
    "probe-t02-host.sh",
    "compare_volume_mounts.py",
    "publish-preflight-evidence.py",
    "run-t02-external.sh",
    "run-t02-measured.sh",
    "run-t02-complete.sh",
    "publish-measured-evidence.py",
}
seen = set()
with tarfile.open(sys.argv[1], "r:gz") as bundle:
    for member in bundle.getmembers():
        raw = member.name
        if "\\" in raw:
            raise SystemExit("ERROR: launcher archive contains a non-portable path")
        normalized = raw[2:] if raw.startswith("./") else raw
        path = PurePosixPath(normalized)
        if path.is_absolute() or any(part in ("..", "") for part in path.parts):
            if normalized not in ("", ".") or not member.isdir():
                raise SystemExit("ERROR: launcher archive contains an unsafe path")
        if member.issym() or member.islnk() or member.isdev() or member.isfifo():
            raise SystemExit("ERROR: launcher archive contains a link or special file")
        if member.isdir():
            continue
        if not member.isfile() or normalized not in required or member.size <= 0:
            raise SystemExit("ERROR: launcher archive contains an unexpected or empty payload file")
        if normalized in seen:
            raise SystemExit("ERROR: launcher archive contains a duplicate payload path")
        seen.add(normalized)
missing = required - seen
if missing:
    raise SystemExit("ERROR: verified launcher archive is incomplete: " + ", ".join(sorted(missing)))
PY

mkdir -m 700 "$WORK_DIR/payload"
tar -xzf "$WORK_DIR/$ARCHIVE_NAME" -C "$WORK_DIR/payload"
bash "$WORK_DIR/payload/run-t02-complete.sh" "$@"
