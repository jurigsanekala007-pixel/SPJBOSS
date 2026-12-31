from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DOCUMENTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256_pdf TEXT NOT NULL,
    rules_hash TEXT NOT NULL,
    nama_file TEXT NOT NULL,
    status_validasi TEXT NOT NULL,
    error_count INTEGER NOT NULL DEFAULT 0,
    warning_count INTEGER NOT NULL DEFAULT 0,
    saldo_akhir INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    UNIQUE (sha256_pdf, rules_hash)
)
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect_database(path: str | Path) -> sqlite3.Connection:
    database_path = Path(path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA synchronous = NORMAL")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def init_database(connection: sqlite3.Connection) -> None:
    connection.execute(DOCUMENTS_TABLE_SQL)
    connection.commit()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def upsert_document(
    connection: sqlite3.Connection,
    *,
    sha256_pdf: str,
    rules_hash: str,
    nama_file: str,
    status_validasi: str,
    error_count: int,
    warning_count: int,
    saldo_akhir: int,
    metadata: dict[str, Any],
    summary: dict[str, Any],
    processed_at: str | None = None,
) -> int:
    timestamp = processed_at or utc_now_iso()
    connection.execute(
        """
        INSERT INTO documents (
            sha256_pdf, rules_hash, nama_file, status_validasi,
            error_count, warning_count, saldo_akhir,
            metadata_json, summary_json, processed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(sha256_pdf, rules_hash) DO UPDATE SET
            nama_file = excluded.nama_file,
            status_validasi = excluded.status_validasi,
            error_count = excluded.error_count,
            warning_count = excluded.warning_count,
            saldo_akhir = excluded.saldo_akhir,
            metadata_json = excluded.metadata_json,
            summary_json = excluded.summary_json,
            processed_at = excluded.processed_at
        """,
        (
            sha256_pdf,
            rules_hash,
            nama_file,
            status_validasi,
            int(error_count),
            int(warning_count),
            int(saldo_akhir),
            _json_dumps(metadata),
            _json_dumps(summary),
            timestamp,
        ),
    )
    connection.commit()
    row = connection.execute(
        "SELECT id FROM documents WHERE sha256_pdf = ? AND rules_hash = ?",
        (sha256_pdf, rules_hash),
    ).fetchone()
    return int(row["id"])


def save_run_result(
    database_path: str | Path,
    run_result: Any,
    *,
    nama_file: str,
) -> int:
    connection = connect_database(database_path)
    try:
        init_database(connection)
        validation = run_result.validation_result
        summary = run_result.summary or {}
        error_count = int(summary.get("finding_counts", {}).get("ERROR", 0))
        warning_count = int(summary.get("finding_counts", {}).get("WARNING", 0))
        saldo_akhir = int(summary.get("saldo_akhir") or 0)
        return upsert_document(
            connection,
            sha256_pdf=run_result.source_sha256,
            rules_hash=run_result.rules_hash,
            nama_file=nama_file,
            status_validasi=validation.status.value if validation else "FAILED",
            error_count=error_count,
            warning_count=warning_count,
            saldo_akhir=saldo_akhir,
            metadata=run_result.metadata,
            summary=summary,
            processed_at=run_result.processed_at,
        )
    finally:
        connection.close()


def list_documents(database_path: str | Path) -> list[dict[str, Any]]:
    path = Path(database_path)
    if not path.exists():
        return []
    connection = connect_database(path)
    try:
        init_database(connection)
        rows = connection.execute(
            """
            SELECT id, sha256_pdf, rules_hash, nama_file, status_validasi,
                   error_count, warning_count, saldo_akhir, processed_at
            FROM documents
            ORDER BY id
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()
