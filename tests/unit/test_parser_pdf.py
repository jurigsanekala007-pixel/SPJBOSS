import copy
import hashlib
import json
from pathlib import Path

import pytest

from src.application.errors import ParserError
from src.config_loader import load_config, rules_hash
from src.contracts import Finding, ParseResult
from src.parser_pdf import PARSER_VERSION, parse_pdf
from src.schemas import FindingStage, Severity

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures"
SYNTHETIC_DIR = FIXTURE_DIR / "synthetic"


def _load(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _synthetic(name: str) -> Path:
    return SYNTHETIC_DIR / name


def _assert_common_result(result: ParseResult, source: Path, config: dict) -> None:
    assert isinstance(result, ParseResult)
    assert result.source_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert result.parser_version == PARSER_VERSION
    assert result.page_count >= 1

    context = result.processing_context
    assert context["parser_profile_id"] == "BKU_UMUM_ARKAS"
    assert context["rules_hash"] == rules_hash(config)
    assert context["locale"] == "id_ID"
    assert context["date_formats"] == ["%d-%m-%Y"]
    assert context["processed_at"]

    accounting = context["row_accounting"]
    assert accounting["raw_rows"] == len(result.raw_rows)
    assert accounting["dropped_rows"] == len(result.dropped_rows)
    assert accounting["candidate_rows"] == len(result.raw_rows) + len(result.dropped_rows)

    sequences = [row["source_sequence"] for row in result.raw_rows]
    assert sequences == sorted(sequences)
    assert len(sequences) == len(set(sequences))
    for row in result.raw_rows:
        assert row["page_number"] >= 1
        assert "raw_cells" in row
        assert "raw_text" in row
        assert "header_map" in row
        assert row["parse_status"] in {"PARSED", "PARTIAL", "AMBIGUOUS"}

    for finding in result.parse_warnings:
        assert isinstance(finding, Finding)
        assert finding.stage == FindingStage.PARSER
        assert finding.rules_hash == context["rules_hash"]
        assert finding.source_ref["source_sha256"] == result.source_sha256
        if finding.severity in {Severity.WARNING, Severity.ERROR}:
            assert finding.code.startswith("BR-IMP-")


def test_synthetic_bku_fixtures_parse_expected_row_counts():
    config = load_config()
    manifest = _load("synthetic_manifest.json")
    for entry in manifest["fixtures"]:
        if entry["kind"] != "synthetic_bku":
            continue
        source = FIXTURE_DIR / entry["path"]
        result = parse_pdf(source)
        _assert_common_result(result, source, config)
        assert len(result.raw_rows) == entry["expected_rows"], entry["path"]
        assert result.dropped_rows == []
        assert result.metadata["bulan"] == "AGUSTUS"
        assert result.metadata["tahun"] == 2026
        assert result.metadata["period"] == "2026-08"
        assert result.metadata["page_footers"]
        assert result.expected_totals["saldo_akhir"] == result.raw_rows[-1]["saldo_rp"]


def test_valid_single_extracts_metadata_columns_and_totals():
    result = parse_pdf(_synthetic("synthetic_valid_single.pdf"))
    assert result.metadata["nama_sekolah"] == "SD CONTOH NEGERI 1"
    assert result.metadata["sumber_dana"] == "BOSP Reguler Perubahan"
    assert result.metadata["saldo_buku_akhir"] == 750000
    assert result.expected_totals == {
        "total_in": 1000000,
        "total_out": 250000,
        "saldo_akhir": 750000,
    }
    assert result.parse_warnings == []

    row = next(item for item in result.raw_rows if item["bukti"] == "BPU001")
    assert row["date"] == "2026-08-07"
    assert row["date_raw"] == "07-08-2026"
    assert row["kegiatan"] == "02.06.01."
    assert row["rekening"] == "5.1.02.01.01.0025"
    assert row["uraian"] == "Kertas Hvs A4"
    assert row["amount_in_rp"] == 0
    assert row["amount_out_rp"] == 250000
    assert row["saldo_rp"] == 750000
    assert row["parse_status"] == "PARSED"
    assert row["table_number"] == 1
    assert row["row_number"] >= 2
    assert row["header_map"]["rekening"] == 2
    assert "\n" in row["raw_cells"][2]


def test_multipage_handles_repeated_numeric_header_and_page_refs():
    result = parse_pdf(_synthetic("synthetic_multipage.pdf"))
    assert result.page_count == 2
    assert len(result.raw_rows) == 21
    assert len(result.metadata["page_footers"]) == 2
    accounting = result.processing_context["row_accounting"]
    assert accounting["table_header_rows"] == 1
    assert accounting["repeated_header_rows"] == 1
    assert {row["page_number"] for row in result.raw_rows} == {1, 2}
    assert all("header_map" in row and row["header_map"] for row in result.raw_rows)
    assert result.parse_warnings == []


def test_reordered_page_header_uses_page_header_map_not_previous_map():
    normal = parse_pdf(_synthetic("synthetic_multipage.pdf"))
    reordered = parse_pdf(_synthetic("synthetic_header_reordered.pdf"))

    assert len(reordered.raw_rows) == len(normal.raw_rows) == 21
    normal_page2 = [row for row in normal.raw_rows if row["page_number"] == 2]
    reordered_page2 = [row for row in reordered.raw_rows if row["page_number"] == 2]
    assert len(normal_page2) == len(reordered_page2) == 6

    assert reordered_page2[0]["header_map"]["saldo_rp"] == 5
    assert reordered_page2[0]["header_map"]["amount_in_rp"] == 6
    assert reordered_page2[0]["header_map"]["amount_out_rp"] == 7
    assert reordered_page2[0]["date_raw"] == "13-08-2026"
    assert reordered_page2[0]["amount_in_rp"] == 0
    assert reordered_page2[0]["amount_out_rp"] == 10000
    assert reordered_page2[0]["saldo_rp"] == 1870000
    for normal_row, reordered_row in zip(normal_page2, reordered_page2):
        for field in (
            "date",
            "kegiatan",
            "rekening",
            "bukti",
            "uraian",
            "amount_in_rp",
            "amount_out_rp",
            "saldo_rp",
        ):
            assert reordered_row[field] == normal_row[field]


def test_edge_rows_preserve_signs_zero_continuation_and_warning():
    result = parse_pdf(_synthetic("synthetic_edge_rows.pdf"))
    assert len(result.raw_rows) == 11

    by_uraian = {row["uraian"]: row for row in result.raw_rows}
    assert by_uraian["Koreksi tanda kurung"]["amount_in_rp"] == -5000
    assert by_uraian["Koreksi minus belakang"]["amount_out_rp"] == -5000
    assert by_uraian["Baris nol informatif"]["amount_in_rp"] == 0
    assert by_uraian["Baris nol informatif"]["amount_out_rp"] == 0
    assert by_uraian["Baris nol informatif"]["saldo_rp"] == 155000

    continuation = by_uraian["lanjutan uraian baris sebelumnya"]
    assert continuation["date"] is None
    assert continuation["amount_in_rp"] is None
    assert continuation["amount_out_rp"] is None
    assert continuation["saldo_rp"] is None
    assert continuation["parse_status"] == "AMBIGUOUS"

    warning = next(item for item in result.parse_warnings if item.code == "BR-IMP-006")
    assert warning.severity == Severity.WARNING
    assert warning.source_ref["page_number"] == 1
    assert warning.source_ref["row_index"] == continuation["row_index"]
    assert result.processing_context["row_accounting"]["ambiguous_rows"] == 1


def test_anomaly_fixture_keeps_rows_for_later_validation():
    result = parse_pdf(_synthetic("synthetic_anomaly.pdf"))
    assert len(result.raw_rows) == 8
    assert result.dropped_rows == []

    formula = next(row for row in result.raw_rows if row["bukti"] == "BPU008")
    assert formula["uraian"] == "=SUM(A1:A2) formula string"
    assert formula["parse_status"] == "PARSED"

    outside_period = next(
        row for row in result.raw_rows if row["date_raw"] == "30-09-2026"
    )
    assert outside_period["date"] == "2026-09-30"
    assert outside_period["uraian"] == "Tanggal luar periode"

    both_sides = next(
        row for row in result.raw_rows if row["uraian"] == "Penerimaan dan pengeluaran satu baris"
    )
    assert both_sides["amount_in_rp"] == 50000
    assert both_sides["amount_out_rp"] == 25000


def test_columns_7_maps_available_headers_and_warns_missing_optional_column():
    result = parse_pdf(_synthetic("synthetic_columns_7.pdf"))
    assert len(result.raw_rows) == 2
    assert result.dropped_rows == []
    assert all(row["header_map"] is not None for row in result.raw_rows)
    assert all("kegiatan" not in row["header_map"] for row in result.raw_rows)
    assert all("rekening" in row["header_map"] for row in result.raw_rows)
    assert all("amount_in_rp" in row["header_map"] for row in result.raw_rows)

    warning = next(item for item in result.parse_warnings if item.code == "BR-IMP-004")
    assert warning.severity == Severity.WARNING
    assert warning.observed_value == ["kegiatan"]
    assert warning.source_ref["page_number"] == 1


def test_tax_cross_period_fixture_not_filtered_by_parser():
    result = parse_pdf(_synthetic("synthetic_tax_cross_period.pdf"))
    assert len(result.raw_rows) == 5
    next_month = next(row for row in result.raw_rows if row["date_raw"] == "02-09-2026")
    assert next_month["date"] == "2026-09-02"
    assert next_month["amount_out_rp"] == 32000
    assert next_month["parse_status"] == "PARSED"


def test_malformed_fixtures_rejected_or_flagged():
    expectations = {
        "malformed_not_pdf.pdf": "BR-IMP-001",
        "malformed_empty.pdf": "BR-IMP-003",
        "malformed_truncated.pdf": "BR-IMP-003",
        "malformed_corrupt.pdf": "BR-IMP-003",
        "malformed_scan_only.pdf": "BR-IMP-003",
    }
    for name, code in expectations.items():
        with pytest.raises(ParserError) as exc_info:
            parse_pdf(_synthetic(name))
        assert exc_info.value.code == code
        assert exc_info.value.message

    broken = parse_pdf(_synthetic("malformed_broken_table.pdf"))
    assert len(broken.raw_rows) == 2
    assert all(row["parse_status"] == "PARTIAL" for row in broken.raw_rows)
    assert any(item.code == "BR-IMP-009" for item in broken.parse_warnings)
    assert broken.metadata["saldo_buku_akhir"] is None
    assert broken.metadata["saldo_bank"] is None
    assert broken.metadata["saldo_tunai"] is None
    assert broken.metadata["page_footers"] == []


def test_preflight_limits_and_missing_file(tmp_path: Path):
    with pytest.raises(ParserError) as exc_info:
        parse_pdf(tmp_path / "missing.pdf")
    assert exc_info.value.code == "BR-IMP-001"

    config = copy.deepcopy(load_config())
    config["parser"]["max_pdf_bytes"] = 100
    with pytest.raises(ParserError) as exc_info:
        parse_pdf(_synthetic("synthetic_valid_single.pdf"), config=config)
    assert exc_info.value.code == "BR-IMP-002"

    config = copy.deepcopy(load_config())
    config["parser"]["max_pages"] = 1
    with pytest.raises(ParserError) as exc_info:
        parse_pdf(_synthetic("synthetic_multipage.pdf"), config=config)
    assert exc_info.value.code == "BR-IMP-002"

    with pytest.raises(ValueError):
        parse_pdf(_synthetic("synthetic_valid_single.pdf"), profile="UNKNOWN")


def test_parser_does_not_modify_source_and_is_deterministic():
    source = _synthetic("synthetic_multipage.pdf")
    before = source.read_bytes()
    before_hash = hashlib.sha256(before).hexdigest()

    first = parse_pdf(source)
    second = parse_pdf(source)

    assert source.read_bytes() == before
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before_hash
    assert first.source_sha256 == second.source_sha256 == before_hash
    assert first.raw_rows == second.raw_rows
    assert first.expected_totals == second.expected_totals
    assert first.metadata == second.metadata


def test_golden_real_fixtures_when_available():
    manifest = _load("real_manifest.json")
    fixtures = [entry for entry in manifest["fixtures"] if entry.get("role") == "golden"]
    if not fixtures or not all((ROOT / entry["path"]).is_file() for entry in fixtures):
        pytest.skip("BLOCKED: golden local reference fixtures not available")

    config = load_config()
    for entry in fixtures:
        path = ROOT / entry["path"]
        result = parse_pdf(path)
        _assert_common_result(result, path, config)
        expected = entry["expected"]
        assert len(result.raw_rows) == expected["rows"]
        assert sum(row["amount_in_rp"] or 0 for row in result.raw_rows) == expected["total_in"]
        assert sum(row["amount_out_rp"] or 0 for row in result.raw_rows) == expected["total_out"]
        assert result.raw_rows[-1]["saldo_rp"] == expected["saldo_akhir"]
        assert result.expected_totals == {
            "total_in": expected["total_in"],
            "total_out": expected["total_out"],
            "saldo_akhir": expected["saldo_akhir"],
        }
        assert result.metadata["saldo_buku_akhir"] == expected["saldo_akhir"]
        assert result.metadata["period"] == entry["period"]
        assert result.metadata["saldo_bank"] is not None
        assert result.metadata["saldo_tunai"] is not None
        assert result.metadata["saldo_bank"] + result.metadata["saldo_tunai"] == expected["saldo_akhir"]
        assert result.page_count == entry["page_count"]
        assert result.dropped_rows == []
        assert result.parse_warnings == []


def test_all_real_bku_umum_regression_fixtures_when_available():
    manifest = _load("real_manifest.json")
    fixtures = [
        entry for entry in manifest["fixtures"] if entry.get("kind") == "bku_umum_arkas"
    ]
    if not fixtures or not all((ROOT / entry["path"]).is_file() for entry in fixtures):
        pytest.skip("BLOCKED: local BKU Umum reference fixtures not available")

    config = load_config()
    for entry in fixtures:
        path = ROOT / entry["path"]
        result = parse_pdf(path)
        _assert_common_result(result, path, config)
        assert result.raw_rows
        assert result.dropped_rows == []
        assert result.metadata["period"] == entry["period"]
        assert result.page_count == entry["page_count"]
        total_in = sum(row["amount_in_rp"] or 0 for row in result.raw_rows)
        total_out = sum(row["amount_out_rp"] or 0 for row in result.raw_rows)
        assert result.expected_totals["total_in"] == total_in
        assert result.expected_totals["total_out"] == total_out
        assert result.expected_totals["saldo_akhir"] == result.raw_rows[-1]["saldo_rp"]
        assert result.expected_totals["saldo_akhir"] == result.metadata["saldo_buku_akhir"]
        assert all(row["parse_status"] == "PARSED" for row in result.raw_rows)
