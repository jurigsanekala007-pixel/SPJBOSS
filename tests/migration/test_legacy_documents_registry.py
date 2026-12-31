import shutil
from pathlib import Path

from src.pipeline import process_pdf
from src.storage_sqlite import connect_database, init_database, list_documents

ROOT = Path(__file__).resolve().parents[2]
LEGACY_DB = ROOT / "tests" / "fixtures" / "synthetic" / "legacy_documents.sqlite"
PDF = ROOT / "tests" / "fixtures" / "synthetic" / "synthetic_valid_single.pdf"

EXPECTED_COLUMNS = [
    "id",
    "sha256_pdf",
    "rules_hash",
    "nama_file",
    "status_validasi",
    "error_count",
    "warning_count",
    "saldo_akhir",
    "metadata_json",
    "summary_json",
    "processed_at",
]


def test_legacy_documents_schema_is_preserved_and_upsert_is_idempotent(tmp_path):
    database = tmp_path / "legacy-copy.sqlite"
    shutil.copy2(LEGACY_DB, database)

    connection = connect_database(database)
    try:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(documents)")]
        assert columns == EXPECTED_COLUMNS

        unique_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='documents'"
        ).fetchone()[0]
        assert "UNIQUE (sha256_pdf, rules_hash)" in unique_sql

        legacy_before = connection.execute("SELECT * FROM documents WHERE id = 1").fetchone()
        assert legacy_before["nama_file"] == "legacy.pdf"
    finally:
        connection.close()

    first = process_pdf(PDF, db_path=database, export_dir=tmp_path / "exports")
    second = process_pdf(PDF, db_path=database, export_dir=tmp_path / "exports")

    assert first.document_id == second.document_id
    documents = list_documents(database)
    assert len(documents) == 2
    assert documents[0]["id"] == 1
    assert documents[0]["sha256_pdf"] == "0" * 64
    assert documents[0]["rules_hash"] == "legacy-rules-hash"
    assert documents[1]["sha256_pdf"] == first.source_sha256
    assert documents[1]["rules_hash"] == first.rules_hash
    assert documents[1]["status_validasi"] == "PASS"
    assert documents[1]["saldo_akhir"] == 750_000

    connection = connect_database(database)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
        count = connection.execute(
            "SELECT COUNT(*) FROM documents WHERE sha256_pdf = ? AND rules_hash = ?",
            (first.source_sha256, first.rules_hash),
        ).fetchone()[0]
        assert count == 1
    finally:
        connection.close()


def test_init_database_creates_exact_documents_table_on_empty_database(tmp_path):
    database = tmp_path / "new.sqlite"
    connection = connect_database(database)
    try:
        init_database(connection)
        columns = [row[1] for row in connection.execute("PRAGMA table_info(documents)")]
        assert columns == EXPECTED_COLUMNS
        indexes = connection.execute("PRAGMA index_list(documents)").fetchall()
        assert any(row[2] == 1 for row in indexes)
    finally:
        connection.close()
