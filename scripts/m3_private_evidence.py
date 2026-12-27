#!/usr/bin/env python3
"""Authenticated encryption for evaluator-only M3 private evidence.

Only ciphertext crosses the host boundary. The 256-bit key is generated while
building the private evaluator image and is never passed through the workflow,
host environment, command line, or public artifacts.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import stat
import tarfile
from io import BytesIO
from pathlib import Path
from typing import Mapping

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"M3PEV1\x00"
KEY_BYTES = 32
KEY_ID_BYTES = 32
NONCE_BYTES = 12
AAD = b"agent-native:m3-private-evidence:v1"
MAX_ENCRYPTED_BYTES = 12 * 1024 * 1024
MAX_ARCHIVE_BYTES = 10 * 1024 * 1024
MAX_MEMBER_BYTES = 4 * 1024 * 1024
ALLOWED_MEMBERS = {
    "private-evidence-manifest.json",
    "seed.bin",
    "fixture.json",
    "fixture-manifest.json",
    "raw-trace.jsonl",
}


class PrivateEvidenceError(ValueError):
    """Stable private-evidence error without secret material."""


def key_identifier(key: bytes) -> str:
    if len(key) != KEY_BYTES:
        raise PrivateEvidenceError("private_evidence_key_length_invalid")
    return hashlib.sha256(key).hexdigest()


def load_private_key(path: str | Path | None = None) -> bytes:
    raw_path = path or os.environ.get(
        "M3_PRIVATE_EVIDENCE_KEY_PATH",
        "/opt/m3-evaluator/.private-evidence.key",
    )
    key_path = Path(raw_path)
    if key_path.is_symlink() or not key_path.is_file():
        raise PrivateEvidenceError("private_evidence_key_missing")
    metadata = key_path.stat()
    if stat.S_IMODE(metadata.st_mode) != 0o400:
        raise PrivateEvidenceError("private_evidence_key_permissions_invalid")
    if hasattr(os, "geteuid") and metadata.st_uid != os.geteuid():
        raise PrivateEvidenceError("private_evidence_key_owner_invalid")
    key = key_path.read_bytes()
    if len(key) != KEY_BYTES:
        raise PrivateEvidenceError("private_evidence_key_length_invalid")
    return key


def build_archive(entries: Mapping[str, bytes]) -> bytes:
    if set(entries) != ALLOWED_MEMBERS:
        raise PrivateEvidenceError("private_evidence_archive_entries_invalid")
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT) as archive:
        for name in sorted(ALLOWED_MEMBERS):
            payload = entries[name]
            if not isinstance(payload, bytes) or len(payload) > MAX_MEMBER_BYTES:
                raise PrivateEvidenceError("private_evidence_archive_member_invalid")
            member = tarfile.TarInfo(name=name)
            member.size = len(payload)
            member.mode = 0o600
            member.mtime = 0
            member.type = tarfile.REGTYPE
            archive.addfile(member, BytesIO(payload))
    result = buffer.getvalue()
    if not result or len(result) > MAX_ARCHIVE_BYTES:
        raise PrivateEvidenceError("private_evidence_archive_size_invalid")
    return result


def read_archive(archive_bytes: bytes) -> dict[str, bytes]:
    if not archive_bytes or len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise PrivateEvidenceError("private_evidence_archive_size_invalid")
    result: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=BytesIO(archive_bytes), mode="r:gz") as archive:
            members = archive.getmembers()
            if len(members) != len(ALLOWED_MEMBERS):
                raise PrivateEvidenceError("private_evidence_archive_entries_invalid")
            for member in members:
                if (
                    member.name not in ALLOWED_MEMBERS
                    or not member.isfile()
                    or member.issym()
                    or member.islnk()
                    or member.size > MAX_MEMBER_BYTES
                    or member.name in result
                ):
                    raise PrivateEvidenceError("private_evidence_archive_member_invalid")
                stream = archive.extractfile(member)
                if stream is None:
                    raise PrivateEvidenceError("private_evidence_archive_member_invalid")
                payload = stream.read(MAX_MEMBER_BYTES + 1)
                if len(payload) != member.size or len(payload) > MAX_MEMBER_BYTES:
                    raise PrivateEvidenceError("private_evidence_archive_member_invalid")
                result[member.name] = payload
    except (tarfile.TarError, OSError, EOFError) as error:
        raise PrivateEvidenceError("private_evidence_archive_invalid") from error
    if set(result) != ALLOWED_MEMBERS:
        raise PrivateEvidenceError("private_evidence_archive_entries_invalid")
    return result


def encrypt_archive(archive_bytes: bytes, key: bytes, *, nonce: bytes | None = None) -> bytes:
    if len(key) != KEY_BYTES or not archive_bytes or len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise PrivateEvidenceError("private_evidence_encryption_input_invalid")
    nonce_value = nonce or secrets.token_bytes(NONCE_BYTES)
    if len(nonce_value) != NONCE_BYTES:
        raise PrivateEvidenceError("private_evidence_nonce_invalid")
    ciphertext = AESGCM(key).encrypt(nonce_value, archive_bytes, AAD)
    return MAGIC + bytes.fromhex(key_identifier(key)) + nonce_value + ciphertext


def decrypt_archive(encrypted_bytes: bytes, key: bytes) -> dict[str, bytes]:
    header_size = len(MAGIC) + KEY_ID_BYTES + NONCE_BYTES
    if (
        len(key) != KEY_BYTES
        or len(encrypted_bytes) <= header_size
        or len(encrypted_bytes) > MAX_ENCRYPTED_BYTES
        or not encrypted_bytes.startswith(MAGIC)
    ):
        raise PrivateEvidenceError("private_evidence_ciphertext_invalid")
    offset = len(MAGIC)
    supplied_key_id = encrypted_bytes[offset:offset + KEY_ID_BYTES]
    offset += KEY_ID_BYTES
    nonce = encrypted_bytes[offset:offset + NONCE_BYTES]
    offset += NONCE_BYTES
    if supplied_key_id.hex() != key_identifier(key):
        raise PrivateEvidenceError("private_evidence_key_id_mismatch")
    try:
        plaintext = AESGCM(key).decrypt(nonce, encrypted_bytes[offset:], AAD)
    except Exception as error:
        raise PrivateEvidenceError("private_evidence_authentication_failed") from error
    return read_archive(plaintext)


def read_encrypted_file(path: str | Path) -> bytes:
    evidence_path = Path(path)
    if evidence_path.is_symlink() or not evidence_path.is_file():
        raise PrivateEvidenceError("private_evidence_file_missing")
    size = evidence_path.stat().st_size
    if size <= 0 or size > MAX_ENCRYPTED_BYTES:
        raise PrivateEvidenceError("private_evidence_file_size_invalid")
    return evidence_path.read_bytes()


def write_encrypted_file(
    archive_bytes: bytes,
    key: bytes,
    output_path: str | Path,
) -> dict[str, object]:
    destination = Path(output_path)
    if destination.exists() or destination.is_symlink():
        raise PrivateEvidenceError("private_evidence_output_collision")
    if destination.parent.is_symlink() or not destination.parent.is_dir():
        raise PrivateEvidenceError("private_evidence_output_directory_invalid")
    encrypted = encrypt_archive(archive_bytes, key)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(destination, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(encrypted)
        stream.flush()
        os.fsync(stream.fileno())
    return {
        "sha256": hashlib.sha256(encrypted).hexdigest(),
        "size_bytes": len(encrypted),
        "key_id": key_identifier(key),
    }
