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

python3 - "$WORK_DIR/releases.json" "${T02_EXPECTED_SOURCE_SHA:-}" > "$WORK_DIR/asset-urls.txt" <<'PY'
import json
import os
import re
import sys

releases = json.load(open(sys.argv[1], encoding="utf-8"))
expected_sha = sys.argv[2].strip()
if not expected_sha:
    raise SystemExit("ERROR: T02_EXPECTED_SOURCE_SHA is required; use the pinned one-curl command")
if not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
    raise SystemExit("ERROR: T02_EXPECTED_SOURCE_SHA must be a full 40-character commit SHA")

def eligible(release, prefix, sha):
    tag = release.get("tag_name", "")
    return (
        tag == f"{prefix}-{sha}"
        and release.get("target_commitish") == sha
        and not release.get("draft")
        and not release.get("prerelease")
        and isinstance(release.get("published_at"), str)
    )

image_releases = []
for release in releases:
    match = re.fullmatch(r"t02-image-([0-9a-f]{40})", str(release.get("tag_name", "")))
    if not match or not eligible(release, "t02-image", match.group(1)):
        continue
    assets = {asset.get("name"): asset for asset in release.get("assets", [])}
    if not {"t02-image-lock.json", "t02-image-lock.json.sha256", "t02-sbom.spdx.json"}.issubset(assets):
        continue
    image_releases.append((release, match.group(1)))

image_releases = [(release, sha) for release, sha in image_releases if sha == expected_sha]
image_releases.sort(key=lambda item: (item[0]["published_at"], item[1]), reverse=True)

if not image_releases:
    target = expected_sha or "latest"
    raise SystemExit(f"ERROR: no complete published T02 image Release exists for source SHA {target}")

image_release, source_sha = image_releases[0]
launcher_tag = f"t02-host-launcher-{source_sha}"
launcher_release = next(
    (release for release in releases if eligible(release, "t02-host-launcher", source_sha)),
    None,
)
if launcher_release is None:
    raise SystemExit(
        f"ERROR: matching T02 host-launcher Release is missing for image source SHA {source_sha}"
    )

archive_name = f"{launcher_tag}.tar.gz"
checksum_name = archive_name + ".sha256"
assets = {asset.get("name"): asset for asset in launcher_release.get("assets", [])}
archive = assets.get(archive_name)
checksum = assets.get(checksum_name)
if not archive or not checksum:
    raise SystemExit("ERROR: matching T02 host-launcher Release is missing its archive or checksum sidecar")

expected_prefix = f"https://github.com/mojtaba-arvin/agent-native/releases/download/{launcher_tag}/"
if archive.get("browser_download_url") != expected_prefix + archive_name:
    raise SystemExit("ERROR: matching T02 launcher archive URL is invalid")
if checksum.get("browser_download_url") != expected_prefix + checksum_name:
    raise SystemExit("ERROR: matching T02 launcher checksum URL is invalid")

# Output is intentionally positional and consumed only by this installer.
print(source_sha)
print(archive["browser_download_url"])
print(checksum["browser_download_url"])
PY

IMAGE_SOURCE_SHA="$(sed -n '1p' "$WORK_DIR/asset-urls.txt")"
ARCHIVE_URL="$(sed -n '2p' "$WORK_DIR/asset-urls.txt")"
CHECKSUM_URL="$(sed -n '3p' "$WORK_DIR/asset-urls.txt")"
[[ "$IMAGE_SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "ERROR: selected T02 image source SHA is invalid" >&2; exit 2; }
export T02_EXPECTED_SOURCE_SHA="$IMAGE_SOURCE_SHA"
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
    "failure_assertions.py",
    "failure-assertions.json",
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
