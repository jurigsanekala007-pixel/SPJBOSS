from __future__ import annotations

import hashlib
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

ARCHIVE_MANIFEST_NAME = "manifest.json"
ARCHIVE_VERSION = "1.0"
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class ArchiveError(ValueError):
    pass


class ArchiveGateError(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class ArchiveFile:
    source_path: Path
    arcname: str
    role: str


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_filename(value: str, *, default: str = "file") -> str:
    stem = Path(value).name
    cleaned = SAFE_FILENAME_RE.sub("_", stem).strip("._")
    return cleaned or default


def validate_arcname(arcname: str) -> str:
    if not arcname or "\\" in arcname or "\x00" in arcname:
        raise ArchiveError(f"Arcname arsip tidak aman: {arcname!r}")
    path = PurePosixPath(arcname)
    if path.is_absolute() or arcname.startswith("/") or arcname.startswith("~"):
        raise ArchiveError(f"Arcname absolute tidak diizinkan: {arcname!r}")
    if any(part in {"", ".."} for part in path.parts):
        raise ArchiveError(f"Arcname traversal tidak diizinkan: {arcname!r}")
    if path.parts and path.parts[0].endswith(":"):
        raise ArchiveError(f"Arcname drive tidak diizinkan: {arcname!r}")
    return path.as_posix()


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")


def _check_final_gate(validation_status: str | None, *, final: bool, verified: bool) -> None:
    if not final:
        return
    if validation_status == "FAIL":
        raise ArchiveGateError("Arsip final ditolak karena validasi FAIL")
    if validation_status != "PASS":
        raise ArchiveGateError(
            "Arsip final ditahan: status validasi WARN atau tidak tersedia; kebijakan WARN masih TBD"
        )
    if not verified:
        raise ArchiveGateError(
            "Arsip final terverifikasi memerlukan workflow TERVERIFIKASI; gunakan arsip DRAFT"
        )


def create_archive_bundle(
    archive_path: str | Path,
    files: Iterable[ArchiveFile | tuple[Path, str, str]],
    *,
    metadata: dict[str, Any] | None = None,
    validation_status: str | None = None,
    rules_hash: str | None = None,
    parser_version: str | None = None,
    final: bool = False,
    verified: bool = False,
    actor: str | None = None,
) -> dict[str, Any]:
    _check_final_gate(validation_status, final=final, verified=verified)

    normalized_files: list[ArchiveFile] = []
    seen_paths: set[str] = set()
    for item in files:
        if isinstance(item, ArchiveFile):
            archive_file = item
        else:
            source_path, arcname, role = item
            archive_file = ArchiveFile(Path(source_path), arcname, role)
        arcname = validate_arcname(archive_file.arcname)
        if arcname in seen_paths:
            raise ArchiveError(f"Arcname duplikat dalam arsip: {arcname}")
        if not archive_file.source_path.is_file():
            raise ArchiveError(f"File arsip tidak ditemukan: {archive_file.source_path}")
        seen_paths.add(arcname)
        normalized_files.append(
            ArchiveFile(archive_file.source_path, arcname, archive_file.role)
        )

    if not normalized_files:
        raise ArchiveError("Manifest arsip wajib memiliki sedikitnya satu file")

    archive_metadata = {
        "archive_version": ARCHIVE_VERSION,
        "created_at": utc_now_iso(),
        "actor": actor,
        "validation_status": validation_status,
        "rules_hash": rules_hash,
        "parser_version": parser_version,
        "metadata": metadata or {},
    }
    metadata_bytes = _canonical_json(archive_metadata)
    metadata_arcname = "metadata/run_metadata.json"
    if metadata_arcname in seen_paths:
        raise ArchiveError(f"Arcname metadata sudah dipakai: {metadata_arcname}")

    manifest_files: list[dict[str, Any]] = []
    for archive_file in normalized_files:
        data = archive_file.source_path.read_bytes()
        manifest_files.append(
            {
                "path": archive_file.arcname,
                "role": archive_file.role,
                "size_bytes": len(data),
                "sha256": sha256_bytes(data),
            }
        )

    manifest_files.append(
        {
            "path": metadata_arcname,
            "role": "METADATA",
            "size_bytes": len(metadata_bytes),
            "sha256": sha256_bytes(metadata_bytes),
        }
    )

    manifest = {
        "manifest_version": ARCHIVE_VERSION,
        "bundle_created_at": archive_metadata["created_at"],
        "actor": actor,
        "validation_status": validation_status,
        "rules_hash": rules_hash,
        "parser_version": parser_version,
        "scope": (metadata or {}).get("scope", {}),
        "file_count": len(manifest_files),
        "files": manifest_files,
    }
    manifest_bytes = _canonical_json(manifest)
    manifest_sha256 = sha256_bytes(manifest_bytes)

    output_path = Path(archive_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for archive_file in normalized_files:
            bundle.write(archive_file.source_path, archive_file.arcname)
        bundle.writestr(metadata_arcname, metadata_bytes)
        bundle.writestr(ARCHIVE_MANIFEST_NAME, manifest_bytes)

    return {
        "archive_path": str(output_path),
        "manifest": manifest,
        "manifest_sha256": manifest_sha256,
        "file_count": len(manifest_files),
        "archive_status": "DRAFT" if not final else "VERIFIED",
    }


def verify_archive_bundle(archive_path: str | Path) -> dict[str, Any]:
    path = Path(archive_path)
    if not path.is_file():
        raise ArchiveError(f"Arsip tidak ditemukan: {path}")

    with zipfile.ZipFile(path, "r") as bundle:
        entry_names = bundle.namelist()
        for name in entry_names:
            validate_arcname(name)

        if ARCHIVE_MANIFEST_NAME not in entry_names:
            raise ArchiveError("manifest.json tidak ditemukan dalam arsip")

        manifest_bytes = bundle.read(ARCHIVE_MANIFEST_NAME)
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ArchiveError("manifest.json tidak valid") from exc

        files = manifest.get("files")
        if not isinstance(files, list) or not files:
            raise ArchiveError("Manifest arsip kosong atau tidak lengkap")

        manifest_paths: set[str] = set()
        for entry in files:
            if not isinstance(entry, dict):
                raise ArchiveError("Entri manifest harus berupa objek")
            arcname = validate_arcname(str(entry.get("path", "")))
            if arcname in manifest_paths:
                raise ArchiveError(f"Path manifest duplikat: {arcname}")
            manifest_paths.add(arcname)
            if not isinstance(entry.get("sha256"), str) or len(entry["sha256"]) != 64:
                raise ArchiveError(f"Hash tidak valid untuk {arcname}")
            if not isinstance(entry.get("size_bytes"), int) or entry["size_bytes"] < 0:
                raise ArchiveError(f"Ukuran tidak valid untuk {arcname}")

        actual_paths = {name for name in entry_names if name != ARCHIVE_MANIFEST_NAME}
        extra = actual_paths - manifest_paths
        missing = manifest_paths - actual_paths
        if extra:
            raise ArchiveError(f"File tidak tercatat dalam manifest: {sorted(extra)}")
        if missing:
            raise ArchiveError(f"File manifest hilang dari arsip: {sorted(missing)}")

        for entry in files:
            arcname = entry["path"]
            data = bundle.read(arcname)
            if len(data) != entry["size_bytes"]:
                raise ArchiveError(f"Ukuran file tidak cocok: {arcname}")
            actual_hash = sha256_bytes(data)
            if actual_hash != entry["sha256"]:
                raise ArchiveError(f"Hash file tidak cocok: {arcname}")

    return {
        "archive_path": str(path),
        "manifest": manifest,
        "manifest_sha256": sha256_bytes(manifest_bytes),
        "file_count": len(files),
        "archive_status": "VERIFIED",
    }
