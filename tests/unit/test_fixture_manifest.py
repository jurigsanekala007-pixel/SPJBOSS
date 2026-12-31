import hashlib
import json
import sqlite3
from pathlib import Path

import pdfplumber
import pytest

from src.sanitizers import safe_join

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures"
SYNTHETIC_MANIFEST = FIXTURE_DIR / "synthetic_manifest.json"
REAL_MANIFEST = FIXTURE_DIR / "real_manifest.json"
SENSITIVE_KEYS = {"npsn", "sekolah", "nama_sekolah", "school", "sumber_dana"}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_manifest_hashes(base_dir: Path, manifest: dict) -> None:
    fixtures = manifest.get("fixtures")
    if not isinstance(fixtures, list) or not fixtures:
        raise ValueError("Manifest has no fixtures")
    seen: set[str] = set()
    for entry in fixtures:
        rel = entry["path"]
        if rel in seen:
            raise ValueError(f"Duplicate fixture path: {rel}")
        seen.add(rel)
        target = safe_join(base_dir, rel)
        if not target.is_file():
            raise ValueError(f"Missing fixture: {rel}")
        data = target.read_bytes()
        if len(data) != entry["size_bytes"]:
            raise ValueError(f"Size mismatch: {rel}")
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"Hash mismatch: {rel}")


def _keys(value: object) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            found.add(key)
            found |= _keys(child)
    elif isinstance(value, list):
        for child in value:
            found |= _keys(child)
    return found


def test_synthetic_manifest_structure_and_hashes():
    manifest = _load(SYNTHETIC_MANIFEST)
    assert manifest["generator"] == "scripts/generate_synthetic_fixtures.py"
    assert len(manifest["fixtures"]) == 15
    verify_manifest_hashes(FIXTURE_DIR, manifest)

    kinds = {entry["kind"] for entry in manifest["fixtures"]}
    assert kinds == {"synthetic_bku", "malformed", "legacy_db"}
    for entry in manifest["fixtures"]:
        assert entry["purpose"]
        if entry["kind"] == "synthetic_bku":
            assert entry["expected_rows"] > 0


def test_manifest_tamper_detected(tmp_path: Path):
    manifest = _load(SYNTHETIC_MANIFEST)
    fixture_dir = tmp_path / "fixtures"
    fixture_dir.mkdir()
    entry = manifest["fixtures"][0]
    target = fixture_dir / entry["path"]
    target.parent.mkdir()
    target.write_bytes((FIXTURE_DIR / entry["path"]).read_bytes())

    verify_manifest_hashes(fixture_dir, {"fixtures": [entry]})

    tampered = dict(entry, sha256="0" * 64)
    with pytest.raises(ValueError, match="Hash mismatch"):
        verify_manifest_hashes(fixture_dir, {"fixtures": [tampered]})

    changed = dict(entry, size_bytes=entry["size_bytes"] + 1)
    with pytest.raises(ValueError, match="Size mismatch"):
        verify_manifest_hashes(fixture_dir, {"fixtures": [changed]})

    with pytest.raises(ValueError, match="no fixtures"):
        verify_manifest_hashes(fixture_dir, {"fixtures": []})


def test_valid_synthetic_pdfs_have_text_and_tables():
    manifest = _load(SYNTHETIC_MANIFEST)
    for entry in manifest["fixtures"]:
        if entry["kind"] != "synthetic_bku":
            continue
        path = FIXTURE_DIR / entry["path"]
        with pdfplumber.open(path) as pdf:
            assert len(pdf.pages) >= 1
            text = "\n".join((page.extract_text() or "") for page in pdf.pages)
            assert "BUKU" in text.replace(" ", "")
            assert "BULAN : AGUSTUS TAHUN : 2026" in text
            assert "NPSN : 99999999" in text
            assert "SD CONTOH NEGERI 1" in text
            assert any(page.extract_tables() for page in pdf.pages)


def test_multipage_and_reordered_headers():
    with pdfplumber.open(FIXTURE_DIR / "synthetic" / "synthetic_multipage.pdf") as pdf:
        assert len(pdf.pages) == 2
        page2_header = pdf.pages[1].extract_tables()[0][0]
        assert page2_header == [str(i) for i in range(1, 9)]

    reordered = [
        "TANGGAL",
        "KODE KEGIATAN",
        "KODE REKENING",
        "NO. BUKTI",
        "URAIAN",
        "SALDO",
        "PENERIMAAN",
        "PENGELUARAN",
    ]
    with pdfplumber.open(FIXTURE_DIR / "synthetic" / "synthetic_header_reordered.pdf") as pdf:
        assert pdf.pages[0].extract_tables()[0][0][:5] == reordered[:5]
        assert pdf.pages[1].extract_tables()[0][0] == reordered


def test_edge_fixture_values_present():
    with pdfplumber.open(FIXTURE_DIR / "synthetic" / "synthetic_edge_rows.pdf") as pdf:
        text = "\n".join((page.extract_text() or "") for page in pdf.pages)
    for needle in ("Tarik Tunai Bank", "Setor Tunai ke Bank", "(5.000)", "5.000-", "lanjutan uraian"):
        assert needle in text

    with pdfplumber.open(FIXTURE_DIR / "synthetic" / "synthetic_tax_cross_period.pdf") as pdf:
        tax_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
    for needle in ("PPN", "PPh 21", "02-09-2026"):
        assert needle in tax_text


def test_columns_7_fixture_has_seven_columns():
    with pdfplumber.open(FIXTURE_DIR / "synthetic" / "synthetic_columns_7.pdf") as pdf:
        header = pdf.pages[0].extract_tables()[0][0]
    assert header == [
        "TANGGAL",
        "KODE REKENING",
        "NO. BUKTI",
        "URAIAN",
        "PENERIMAAN",
        "PENGELUARAN",
        "SALDO",
    ]


def test_malformed_fixtures_behave_as_declared():
    synthetic = FIXTURE_DIR / "synthetic"
    assert not (synthetic / "malformed_not_pdf.pdf").read_bytes().startswith(b"%PDF")
    assert (synthetic / "malformed_empty.pdf").stat().st_size == 0

    for name in (
        "malformed_not_pdf.pdf",
        "malformed_empty.pdf",
        "malformed_truncated.pdf",
        "malformed_corrupt.pdf",
    ):
        with pytest.raises(Exception):
            with pdfplumber.open(synthetic / name):
                pass

    with pdfplumber.open(synthetic / "malformed_scan_only.pdf") as pdf:
        assert (pdf.pages[0].extract_text() or "").strip() == ""
        assert pdf.pages[0].extract_tables() == []

    with pdfplumber.open(synthetic / "malformed_broken_table.pdf") as pdf:
        text = pdf.pages[0].extract_text() or ""
        assert "TANGGAL" in text
        assert pdf.pages[0].extract_tables() == []


def test_legacy_sqlite_fixture_schema_and_unique_key():
    db_path = FIXTURE_DIR / "synthetic" / "legacy_documents.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(documents)")]
        assert columns == [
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

        unique_columns: list[list[str]] = []
        for index in conn.execute("PRAGMA index_list(documents)").fetchall():
            index_name = index[1]
            if index[2]:
                cols = [row[2] for row in conn.execute(f"PRAGMA index_info('{index_name}')")]
                unique_columns.append(cols)
        assert ["sha256_pdf", "rules_hash"] in unique_columns
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
    finally:
        conn.close()


def test_real_manifest_has_no_private_identifiers():
    manifest = _load(REAL_MANIFEST)
    assert manifest["fixtures"]
    assert not (_keys(manifest) & SENSITIVE_KEYS)
    assert manifest["sensitivity"] == "restricted_local_only"

    golden = {entry["fixture_id"]: entry for entry in manifest["fixtures"] if entry["role"] == "golden"}
    assert set(golden) == {"bku_umum_2026_08", "bku_umum_2026_09"}
    assert golden["bku_umum_2026_08"]["expected"] == {
        "rows": 36,
        "total_in": 61479200,
        "total_out": 16969500,
        "saldo_akhir": 44509700,
    }
    assert golden["bku_umum_2026_09"]["expected"] == {
        "rows": 57,
        "total_in": 49540900,
        "total_out": 13151000,
        "saldo_akhir": 36389900,
    }


def test_real_manifest_hashes_or_blocked():
    manifest = _load(REAL_MANIFEST)
    assert len(manifest["fixtures"]) == 20
    if not all((ROOT / entry["path"]).is_file() for entry in manifest["fixtures"]):
        pytest.skip("BLOCKED: local reference fixtures not available")
    verify_manifest_hashes(ROOT, manifest)
