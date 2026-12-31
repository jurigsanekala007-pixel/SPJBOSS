import copy
import json
from pathlib import Path

import pytest

from src.config_loader import load_config, rules_hash
from src.contracts import NormalizedDataset, ParseResult
from src.normalizer_bku import (
    FINGERPRINT_VERSION,
    GROUP_KEY_VERSION,
    METRIC_DEFINITIONS_VERSION,
    NORMALIZER_VERSION,
    normalize,
    normalize_bku,
)
from src.parser_pdf import parse_pdf
from src.schemas import FindingStage, Severity

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures"
SYNTHETIC_DIR = FIXTURE_DIR / "synthetic"


def _load(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _synthetic(name: str) -> Path:
    return SYNTHETIC_DIR / name


def _normalize_file(name: str, config: dict | None = None) -> NormalizedDataset:
    return normalize_bku(parse_pdf(_synthetic(name)), config)


def _by_sequence(dataset: NormalizedDataset) -> dict[int, dict]:
    return {row["source_sequence"]: row for row in dataset.detail_rows}


def _stable_view(dataset: NormalizedDataset) -> tuple:
    warnings = [
        (
            warning.code,
            warning.severity,
            warning.message,
            warning.stage,
            warning.source_ref,
            warning.entity_ref,
            warning.observed_value,
            warning.expected_value,
            warning.rules_hash,
        )
        for warning in dataset.normalization_warnings
    ]
    return (
        dataset.detail_rows,
        dataset.master_groups,
        dataset.account_rows,
        dataset.tax_controls,
        dataset.row_links,
        warnings,
        dataset.metric_definitions_version,
    )


def _row(index: int, **overrides) -> dict:
    base = {
        "row_index": index,
        "source_sequence": index,
        "page_number": 1,
        "table_number": 1,
        "row_number": index + 1,
        "header_map": {},
        "raw_cells": [f"cell-{index}"],
        "raw_text": f"raw row {index}",
        "parse_status": "PARSED",
        "date_raw": None,
        "date": None,
        "kegiatan": None,
        "rekening": None,
        "bukti": None,
        "uraian": None,
        "amount_in_raw": "0",
        "amount_in_rp": 0,
        "amount_out_raw": "0",
        "amount_out_rp": 0,
        "saldo_raw": "0",
        "saldo_rp": 0,
    }
    base.update(overrides)
    return base


def _parse_result(
    rows: list[dict],
    *,
    metadata: dict | None = None,
    source_sha256: str = "a" * 64,
) -> ParseResult:
    meta = {
        "bulan": "AGUSTUS",
        "tahun": 2026,
        "period": "2026-08",
        "npsn": "99999999",
        "nama_sekolah": "SD CONTOH NEGERI 1",
        "sumber_dana": "BOSP Reguler Perubahan",
    }
    if metadata:
        meta.update(metadata)
    config = load_config()
    return ParseResult(
        source_sha256=source_sha256,
        parser_version="0.1.0-baseline",
        metadata=meta,
        raw_rows=rows,
        expected_totals={},
        parse_warnings=[],
        dropped_rows=[],
        page_count=1,
        processing_context={
            "parser_profile_id": "BKU_UMUM_ARKAS",
            "parser_version": "0.1.0-baseline",
            "rules_hash": rules_hash(config),
            "locale": "id_ID",
            "processed_at": "2026-12-31T00:00:00+00:00",
        },
    )


def test_synthetic_valid_single_classifies_and_isolates_opening_balance():
    parsed = parse_pdf(_synthetic("synthetic_valid_single.pdf"))
    dataset = normalize_bku(parsed)

    assert isinstance(dataset, NormalizedDataset)
    assert dataset.metric_definitions_version == METRIC_DEFINITIONS_VERSION
    assert NORMALIZER_VERSION
    assert normalize is normalize_bku

    assert len(dataset.detail_rows) == len(parsed.raw_rows) == 6
    assert [row["entry_type"] for row in dataset.detail_rows] == [
        "SALDO_AWAL",
        "SALDO_AWAL",
        "PENERIMAAN",
        "BELANJA",
        "BUNGA",
        "PAJAK_BUNGA",
    ]
    assert [
        (row["amount_in_rp"], row["amount_out_rp"])
        for row in dataset.detail_rows
    ] == [
        (0, 0),
        (0, 0),
        (1_000_000, 0),
        (0, 250_000),
        (0, 0),
        (0, 0),
    ]

    opening = dataset.detail_rows[:2]
    assert all(row["group_key"].startswith("NON-BUKTI:") for row in opening)
    assert opening[0]["group_key"] != opening[1]["group_key"]
    assert sum(
        row["amount_in_rp"]
        for row in dataset.detail_rows
        if row["entry_type"] == "PENERIMAAN"
    ) == 1_000_000
    assert not any(
        row["entry_type"] == "PENERIMAAN" for row in opening
    )

    assert len(dataset.master_groups) == 6
    groups = {
        group["receipt_number"]: group
        for group in dataset.master_groups
        if group["receipt_number"] is not None
    }
    assert groups["BBU02"]["category"] == "PENERIMAAN"
    assert groups["BBU02"]["amount_in_rp"] == 1_000_000
    assert groups["BBU02"]["amount_out_rp"] == 0
    assert groups["BPU001"]["category"] == "BELANJA_BPU"
    assert groups["BPU001"]["amount_out_rp"] == 250_000
    assert groups["BPU001"]["group_status"] == "ACTIVE"
    assert {
        group["category"]
        for group in dataset.master_groups
        if group["receipt_number"] is None
    } == {"SALDO_AWAL", "BUNGA", "PAJAK_BUNGA"}

    account = next(
        row for row in dataset.account_rows if row["account_code"] == "5.1.02.01.01.0025"
    )
    assert account["amount_out_rp"] == 250_000
    assert account["allocated_amount_rp"] == 250_000
    assert account["code_status"] == "PRESENT"
    assert account["allocation_note"] is None

    assert len(dataset.tax_controls) == 1
    tax = dataset.tax_controls[0]
    assert tax["source_sequence"] == 6
    assert tax["tax_type_code"] == "PAJAK_BUNGA"
    assert tax["event_type"] == "INTEREST"
    assert tax["amount_rp"] == 0
    assert tax["pair_status"] == "UNPAIRED"
    assert tax["pair_key"] is None
    assert tax["pairing_policy"] == "TBD"
    assert tax["review_required"] is True

    assert dataset.normalization_warnings == []
    assert len(dataset.row_links) == 6
    for detail, link in zip(dataset.detail_rows, dataset.row_links):
        assert detail["source_sequence"] == link["source_sequence"]
        assert detail["row_fingerprint"] == link["row_fingerprint"]
        assert detail["group_key"] == link["group_key"]
        assert detail["line_key"] == link["line_key"]
        assert detail["source_ref"] == link["source_ref"]
        assert detail["source_ref"]["source_sha256"] == parsed.source_sha256
        assert detail["fingerprint_version"] == FINGERPRINT_VERSION
        assert len(detail["row_fingerprint"]) == 64


def test_opening_balance_positive_value_is_not_revenue_or_mutation():
    parsed = parse_pdf(_synthetic("synthetic_opening_positive.pdf"))
    dataset = normalize_bku(parsed)

    assert [row["entry_type"] for row in dataset.detail_rows] == [
        "SALDO_AWAL",
        "BELANJA",
    ]
    opening = dataset.detail_rows[0]
    assert opening["amount_in_rp"] == 0
    assert opening["amount_out_rp"] == 0
    assert opening["balance_source_rp"] == 150_000
    assert opening["group_key"].startswith("NON-BUKTI:")
    assert dataset.master_groups[0]["category"] == "SALDO_AWAL"
    assert dataset.master_groups[0]["amount_in_rp"] == 0
    assert dataset.master_groups[0]["amount_out_rp"] == 0
    assert sum(
        row["amount_in_rp"]
        for row in dataset.detail_rows
        if row["entry_type"] == "PENERIMAAN"
    ) == 0


def test_multipage_and_reordered_header_preserve_rows_and_group_context():
    normal_parsed = parse_pdf(_synthetic("synthetic_multipage.pdf"))
    reordered_parsed = parse_pdf(_synthetic("synthetic_header_reordered.pdf"))
    normal = normalize_bku(normal_parsed)
    reordered = normalize_bku(reordered_parsed)

    assert len(normal.detail_rows) == len(reordered.detail_rows) == 21
    fields = (
        "source_sequence",
        "line_sequence",
        "entry_type",
        "transaction_date",
        "receipt_number_raw",
        "activity_code",
        "account_code",
        "description",
        "amount_in_rp",
        "amount_out_rp",
        "balance_source_rp",
        "is_continuation",
    )
    assert [
        tuple(row[field] for field in fields) for row in normal.detail_rows
    ] == [
        tuple(row[field] for field in fields) for row in reordered.detail_rows
    ]
    assert len(normal.master_groups) == len(reordered.master_groups) == 21
    assert all(group["line_count"] == 1 for group in normal.master_groups)
    assert {row["source_ref"]["page_number"] for row in normal.detail_rows} == {1, 2}
    assert all(
        row["account_code"] == "5.1.02.01.01.0025"
        for row in normal.detail_rows
        if row["entry_type"] == "BELANJA"
    )
    assert len(normal.row_links) == len(reordered.row_links) == 21
    assert GROUP_KEY_VERSION == normal.master_groups[0]["group_key_version"]
    assert all(
        "BUKTI:" in group["group_key"]
        for group in normal.master_groups
        if group["receipt_number"] is not None
    )


def test_edge_rows_continuation_mutation_correction_and_non_bukti_keys():
    parsed = parse_pdf(_synthetic("synthetic_edge_rows.pdf"))
    dataset = normalize_bku(parsed)

    assert len(dataset.detail_rows) == len(parsed.raw_rows) == 11
    assert [row["entry_type"] for row in dataset.detail_rows] == [
        "SALDO_AWAL",
        "SALDO_AWAL",
        "MUTASI_KAS",
        "MUTASI_KAS",
        "PENERIMAAN",
        "BELANJA",
        "KOREKSI",
        "KOREKSI",
        "BELANJA",
        "BELANJA",
        "BELANJA",
    ]
    by_seq = _by_sequence(dataset)
    assert (by_seq[7]["amount_in_rp"], by_seq[7]["amount_out_rp"]) == (-5_000, 0)
    assert (by_seq[8]["amount_in_rp"], by_seq[8]["amount_out_rp"]) == (0, -5_000)
    assert (by_seq[11]["amount_in_rp"], by_seq[11]["amount_out_rp"]) == (0, 0)
    assert by_seq[11]["balance_source_rp"] == 155_000

    continuation = by_seq[10]
    parent = by_seq[9]
    assert parent["receipt_number_raw"] == "BPU003"
    assert continuation["is_continuation"] == 1
    assert continuation["group_key"] == parent["group_key"]
    assert continuation["line_sequence"] == 2
    assert continuation["transaction_date"] == "2026-08-06"
    assert continuation["date_source"] == "FORWARD_FILLED"
    assert continuation["account_code"] == parent["account_code"]
    assert continuation["activity_code"] == parent["activity_code"]
    assert continuation["amount_in_rp"] is None
    assert continuation["amount_out_rp"] is None
    assert set(continuation["inherited_fields"]) == {
        "transaction_date",
        "account_code",
        "activity_code",
    }

    master_by_key = {group["group_key"]: group for group in dataset.master_groups}
    parent_group = master_by_key[parent["group_key"]]
    assert parent_group["line_count"] == 2
    assert parent_group["financial_line_count"] == 1
    assert parent_group["amount_in_rp"] == 0
    assert parent_group["amount_out_rp"] == 10_000
    assert parent_group["source_sequences"] == [9, 10]
    assert parent_group["entry_types"] == ["BELANJA"]
    assert parent_group["category"] == "BELANJA_BPU"
    assert parent_group["group_status"] == "REVIEW"

    account = next(
        row
        for row in dataset.account_rows
        if row["group_key"] == parent["group_key"]
        and row["account_code"] == parent["account_code"]
    )
    assert account["amount_out_rp"] == 10_000
    assert account["allocated_amount_rp"] == 10_000
    assert account["line_keys"] == parent_group["line_keys"]

    non_bukti = [
        row
        for row in dataset.detail_rows
        if row["receipt_number_raw"] is None and row["is_continuation"] == 0
    ]
    assert len(non_bukti) == 6
    assert all(row["group_key"].startswith("NON-BUKTI:") for row in non_bukti)
    assert len({row["group_key"] for row in non_bukti}) == 6
    assert dataset.normalization_warnings == []

    again = normalize_bku(parsed)
    assert [row["group_key"] for row in dataset.detail_rows] == [
        row["group_key"] for row in again.detail_rows
    ]
    link = dataset.row_links[9]
    assert link["source_sequence"] == 10
    assert link["source_fields"]["date_raw"] is None
    assert link["source_fields"]["amount_in_raw"] is None
    assert link["source_fields"]["uraian"] == "lanjutan uraian baris sebelumnya"
    assert link["line_key"] == continuation["line_key"]


def test_anomaly_fixture_preserves_duplicates_codes_formula_and_row_side():
    parsed = parse_pdf(_synthetic("synthetic_anomaly.pdf"))
    dataset = normalize_bku(parsed)
    by_seq = _by_sequence(dataset)

    assert len(dataset.detail_rows) == len(dataset.row_links) == 8
    assert by_seq[2]["receipt_number_raw"] == by_seq[3]["receipt_number_raw"] == "BPU001"
    assert by_seq[2]["group_key"] == by_seq[3]["group_key"]
    duplicate_group = next(
        group
        for group in dataset.master_groups
        if group["group_key"] == by_seq[2]["group_key"]
    )
    assert duplicate_group["line_count"] == 2
    assert duplicate_group["financial_line_count"] == 2
    assert duplicate_group["amount_in_rp"] == 1_000_000
    assert duplicate_group["amount_out_rp"] == 0

    missing = by_seq[4]
    assert missing["account_code"] is None
    assert missing["account_code_status"] == "MISSING"
    unknown = by_seq[5]
    assert unknown["account_code"] == "9.9.9.9.9.9"
    assert unknown["account_code_status"] == "UNKNOWN_FORMAT"
    unknown_account = next(
        row
        for row in dataset.account_rows
        if row["group_key"] == unknown["group_key"]
    )
    assert unknown_account["account_code"] == "9.9.9.9.9.9"
    assert unknown_account["allocation_note"] == "FORMAT_REKENING_TIDAK_DIKENAL"

    assert by_seq[6]["transaction_date"] == "2026-09-30"
    assert by_seq[7]["amount_in_rp"] == 50_000
    assert by_seq[7]["amount_out_rp"] == 25_000
    assert by_seq[7]["entry_type"] == "LAINNYA"
    dual_group = next(
        group
        for group in dataset.master_groups
        if group["group_key"] == by_seq[7]["group_key"]
    )
    assert dual_group["has_dual_side"] is True
    assert dual_group["needs_review"] is True
    assert dual_group["group_status"] == "REVIEW"
    assert by_seq[8]["description"] == "=SUM(A1:A2) formula string"

    codes = [warning.code for warning in dataset.normalization_warnings]
    assert codes.count("BR-TRX-012") == 2
    assert codes.count("BR-TRX-004") == 1
    assert "BR-TRX-001" not in codes
    code_warnings = [
        warning
        for warning in dataset.normalization_warnings
        if warning.code == "BR-TRX-012"
    ]
    assert [warning.observed_value for warning in code_warnings] == [
        None,
        "9.9.9.9.9.9",
    ]
    for warning in dataset.normalization_warnings:
        assert warning.stage == FindingStage.NORMALIZER
        assert warning.severity == Severity.WARNING
        assert warning.rules_hash == rules_hash(load_config())


def test_tax_cross_period_rows_keep_order_dates_and_no_speculative_pairing():
    parsed = parse_pdf(_synthetic("synthetic_tax_cross_period.pdf"))
    dataset = normalize_bku(parsed)
    by_seq = _by_sequence(dataset)

    assert len(dataset.detail_rows) == 5
    expense = by_seq[2]
    assert expense["entry_type"] == "BELANJA"
    assert expense["description"] == "Belanja kena PPN"
    assert expense["tax_type_code"] is None
    assert expense["tax_event_type"] is None
    assert expense["amount_out_rp"] == 111_000

    tax_rows = dataset.detail_rows[2:]
    assert [row["entry_type"] for row in tax_rows] == ["PAJAK", "PAJAK", "PAJAK"]
    assert [row["source_sequence"] for row in tax_rows] == [3, 4, 5]
    assert [row["transaction_date"] for row in tax_rows] == [
        "2026-08-25",
        "2026-08-31",
        "2026-09-02",
    ]

    assert [tax["source_sequence"] for tax in dataset.tax_controls] == [3, 4, 5]
    assert [tax["tax_type_code"] for tax in dataset.tax_controls] == [
        "PPN",
        "PPh 21",
        "PAJAK_LAIN",
    ]
    assert [tax["event_type"] for tax in dataset.tax_controls] == [
        "SETTLED",
        "SETTLED",
        "SETTLED",
    ]
    assert [tax["amount_rp"] for tax in dataset.tax_controls] == [
        11_000,
        21_000,
        32_000,
    ]
    assert [tax["event_period"] for tax in dataset.tax_controls] == [
        "2026-08",
        "2026-08",
        "2026-09",
    ]
    assert all(tax["period"] == "2026-08" for tax in dataset.tax_controls)
    for tax in dataset.tax_controls:
        assert tax["pair_key"] is None
        assert tax["pair_status"] == "UNPAIRED"
        assert tax["paired_source_sequences"] == []
        assert tax["difference_rp"] is None
        assert tax["review_required"] is True
        assert tax["pairing_policy"] == "TBD"
    assert dataset.normalization_warnings == []


def test_forward_fill_resets_between_groups_and_document_scope():
    rows = [
        _row(
            1,
            date="2026-08-01",
            date_raw="01-08-2026",
            bukti="BPU001",
            rekening="5.1.02.01.01.0025",
            kegiatan="02.06.01.",
            uraian="Belanja satu",
            amount_out_raw="10.000",
            amount_out_rp=10_000,
            saldo_raw="90.000",
            saldo_rp=90_000,
        ),
        _row(
            2,
            parse_status="AMBIGUOUS",
            uraian="lanjutan uraian baris sebelumnya",
            amount_in_raw=None,
            amount_in_rp=None,
            amount_out_raw=None,
            amount_out_rp=None,
            saldo_raw=None,
            saldo_rp=None,
        ),
        _row(
            3,
            bukti="BPU001",
            uraian="Belanja kedua bukti sama tanpa tanggal",
            amount_out_raw="5.000",
            amount_out_rp=5_000,
        ),
        _row(
            4,
            bukti="BPU002",
            rekening="5.1.02.01.01.0026",
            uraian="Belanja grup baru tanpa tanggal",
            amount_out_raw="7.000",
            amount_out_rp=7_000,
        ),
        _row(
            5,
            uraian="Penerimaan tanpa bukti",
            amount_in_raw="2.000",
            amount_in_rp=2_000,
        ),
    ]
    parsed = _parse_result(rows)
    dataset = normalize_bku(parsed)
    by_seq = _by_sequence(dataset)

    assert by_seq[2]["is_continuation"] == 1
    assert by_seq[2]["transaction_date"] == "2026-08-01"
    assert by_seq[2]["group_key"] == by_seq[1]["group_key"]

    assert by_seq[3]["is_continuation"] == 0
    assert by_seq[3]["transaction_date"] == "2026-08-01"
    assert by_seq[3]["date_source"] == "FORWARD_FILLED"
    assert by_seq[3]["receipt_number_raw"] == "BPU001"
    assert by_seq[3]["group_key"] == by_seq[1]["group_key"]
    assert by_seq[3]["account_code"] == "5.1.02.01.01.0025"
    assert by_seq[3]["activity_code"] == "02.06.01."
    assert "transaction_date" in by_seq[3]["inherited_fields"]

    group_bpu001 = next(
        group
        for group in dataset.master_groups
        if group["group_key"] == by_seq[1]["group_key"]
    )
    assert group_bpu001["line_count"] == 3
    assert group_bpu001["financial_line_count"] == 2
    assert group_bpu001["amount_out_rp"] == 15_000

    assert by_seq[4]["transaction_date"] is None
    assert by_seq[4]["date_source"] is None
    assert by_seq[4]["group_key"] != by_seq[1]["group_key"]
    assert by_seq[4]["account_code"] == "5.1.02.01.01.0026"
    group_bpu002 = next(
        group
        for group in dataset.master_groups
        if group["group_key"] == by_seq[4]["group_key"]
    )
    assert group_bpu002["group_date"] is None
    assert group_bpu002["amount_out_rp"] == 7_000

    assert by_seq[5]["entry_type"] == "PENERIMAAN"
    assert by_seq[5]["transaction_date"] is None
    assert by_seq[5]["group_key"].startswith("NON-BUKTI:")
    assert by_seq[5]["amount_in_rp"] == 2_000

    other_scope = normalize_bku(
        _parse_result(
            rows[:3],
            metadata={"period": "2026-09"},
            source_sha256="b" * 64,
        )
    )
    assert {row["group_key"] for row in dataset.detail_rows}.isdisjoint(
        {row["group_key"] for row in other_scope.detail_rows}
    )


def test_multi_account_same_receipt_links_lines_without_double_count():
    rows = [
        _row(
            1,
            date="2026-08-02",
            date_raw="02-08-2026",
            bukti="BPU010",
            rekening="5.1.02.01.01.0025",
            kegiatan="02.06.01.",
            uraian="Belanja multi rekening",
            amount_out_raw="10.000",
            amount_out_rp=10_000,
        ),
        _row(
            2,
            date="2026-08-02",
            date_raw="02-08-2026",
            bukti="BPU010",
            rekening="5.1.02.01.01.0026",
            kegiatan="02.06.02.",
            uraian="Belanja multi rekening kedua",
            amount_out_raw="15.000",
            amount_out_rp=15_000,
        ),
        _row(
            3,
            date="2026-08-02",
            date_raw="02-08-2026",
            bukti="BPU010",
            rekening="5.1.02.01.01.0025",
            kegiatan="02.06.01.",
            uraian="Belanja multi rekening ketiga",
            amount_out_raw="5.000",
            amount_out_rp=5_000,
        ),
    ]
    dataset = normalize_bku(_parse_result(rows))

    assert len(dataset.detail_rows) == 3
    assert len({row["group_key"] for row in dataset.detail_rows}) == 1
    assert [row["line_sequence"] for row in dataset.detail_rows] == [1, 2, 3]
    group = dataset.master_groups[0]
    assert group["line_count"] == 3
    assert group["financial_line_count"] == 3
    assert group["amount_out_rp"] == 30_000
    assert group["category"] == "BELANJA_BPU"

    accounts = {row["account_code"]: row for row in dataset.account_rows}
    assert set(accounts) == {"5.1.02.01.01.0025", "5.1.02.01.01.0026"}
    assert accounts["5.1.02.01.01.0025"]["amount_out_rp"] == 15_000
    assert accounts["5.1.02.01.01.0025"]["source_sequences"] == [1, 3]
    assert accounts["5.1.02.01.01.0026"]["amount_out_rp"] == 15_000
    assert sum(row["allocated_amount_rp"] for row in dataset.account_rows) == 30_000
    assert len(dataset.row_links) == 3
    assert len(dataset.normalization_warnings) == 0


def test_classification_precedence_manual_cases():
    rows = [
        _row(1, uraian="Saldo Awal Kas", amount_in_rp=5_000, amount_in_raw="5.000"),
        _row(
            2,
            uraian="Tarik Tunai Bank",
            amount_out_rp=10_000,
            amount_out_raw="10.000",
        ),
        _row(
            3,
            uraian="Setor PPh 21",
            amount_out_rp=1_000,
            amount_out_raw="1.000",
        ),
        _row(
            4,
            uraian="Belanja kena PPN",
            rekening="5.1.02.01.01.0025",
            amount_out_rp=2_000,
            amount_out_raw="2.000",
        ),
        _row(5, uraian="Bunga Bank", amount_in_rp=100, amount_in_raw="100"),
        _row(
            6,
            uraian="Pajak Bunga",
            amount_out_rp=20,
            amount_out_raw="20",
        ),
        _row(7, uraian="Retur belanja", amount_in_rp=300, amount_in_raw="300"),
        _row(
            8,
            uraian="Penerimaan dan pengeluaran",
            amount_in_rp=50,
            amount_out_rp=25,
        ),
        _row(9, uraian="Tanpa kategori"),
    ]
    dataset = normalize_bku(_parse_result(rows))
    assert [row["entry_type"] for row in dataset.detail_rows] == [
        "SALDO_AWAL",
        "MUTASI_KAS",
        "PAJAK",
        "BELANJA",
        "BUNGA",
        "PAJAK_BUNGA",
        "KOREKSI",
        "LAINNYA",
        "LAINNYA",
    ]
    by_seq = _by_sequence(dataset)
    assert by_seq[1]["amount_in_rp"] == 5_000
    assert by_seq[8]["amount_in_rp"] == 50
    assert by_seq[8]["amount_out_rp"] == 25
    codes = [warning.code for warning in dataset.normalization_warnings]
    assert codes.count("BR-TRX-004") == 1
    assert codes.count("BR-TRX-001") == 1
    assert len(dataset.tax_controls) == 2
    assert [tax["event_type"] for tax in dataset.tax_controls] == [
        "SETTLED",
        "INTEREST",
    ]


def test_columns_7_broken_fallback_and_empty_input_keep_rows():
    columns = _normalize_file("synthetic_columns_7.pdf")
    assert len(columns.detail_rows) == 2
    assert len(columns.row_links) == 2
    assert len(columns.master_groups) == 2
    assert any(
        warning.code == "BR-TRX-012"
        for warning in columns.normalization_warnings
    )

    broken_parsed = parse_pdf(_synthetic("malformed_broken_table.pdf"))
    broken = normalize_bku(broken_parsed)
    assert len(broken.detail_rows) == len(broken_parsed.raw_rows) == 2
    assert len(broken.row_links) == 2
    assert all(row["parse_status"] == "PARTIAL" for row in broken.detail_rows)
    assert all(row["needs_review"] for row in broken.detail_rows)
    assert all(row["source_ref"]["source_sha256"] == broken_parsed.source_sha256
               for row in broken.detail_rows)

    empty = normalize_bku(_parse_result([]))
    assert empty.detail_rows == []
    assert empty.master_groups == []
    assert empty.account_rows == []
    assert empty.tax_controls == []
    assert empty.row_links == []
    assert empty.normalization_warnings == []
    assert empty.metric_definitions_version == METRIC_DEFINITIONS_VERSION


def test_normalization_is_deterministic_and_fingerprints_trace_source():
    config = load_config()
    for name in (
        "synthetic_valid_single.pdf",
        "synthetic_edge_rows.pdf",
        "synthetic_anomaly.pdf",
        "synthetic_tax_cross_period.pdf",
    ):
        parsed = parse_pdf(_synthetic(name))
        first = normalize_bku(parsed, config)
        second = normalize_bku(parsed, config)
        assert _stable_view(first) == _stable_view(second)

    parsed = parse_pdf(_synthetic("synthetic_valid_single.pdf"))
    baseline = normalize_bku(parsed, config)
    changed = copy.deepcopy(parsed)
    changed.raw_rows[0]["raw_cells"][0] = "changed-source-cell"
    mutated = normalize_bku(changed, config)

    baseline_by_seq = _by_sequence(baseline)
    mutated_by_seq = _by_sequence(mutated)
    assert (
        baseline_by_seq[1]["row_fingerprint"]
        != mutated_by_seq[1]["row_fingerprint"]
    )
    for sequence in range(2, 7):
        assert (
            baseline_by_seq[sequence]["row_fingerprint"]
            == mutated_by_seq[sequence]["row_fingerprint"]
        )
        assert (
            baseline_by_seq[sequence]["group_key"]
            == mutated_by_seq[sequence]["group_key"]
        )


def test_golden_real_normalization_when_available():
    manifest = _load("real_manifest.json")
    fixtures = [entry for entry in manifest["fixtures"] if entry.get("role") == "golden"]
    if not fixtures or not all((ROOT / entry["path"]).is_file() for entry in fixtures):
        pytest.skip("BLOCKED: golden local reference fixtures not available")

    config = load_config()
    for entry in fixtures:
        parsed = parse_pdf(ROOT / entry["path"])
        dataset = normalize_bku(parsed, config)
        expected = entry["expected"]
        assert len(dataset.detail_rows) == expected["rows"]
        assert len(dataset.row_links) == expected["rows"]
        assert sum(row["amount_in_rp"] or 0 for row in dataset.detail_rows) == expected["total_in"]
        assert sum(row["amount_out_rp"] or 0 for row in dataset.detail_rows) == expected["total_out"]
        assert dataset.normalization_warnings == []
        types = {row["entry_type"] for row in dataset.detail_rows}
        assert {
            "SALDO_AWAL",
            "BELANJA",
            "MUTASI_KAS",
            "PAJAK",
            "BUNGA",
            "PAJAK_BUNGA",
        } <= types
        assert all(
            row["source_ref"]["source_sha256"] == parsed.source_sha256
            for row in dataset.detail_rows
        )


def test_all_real_bku_umum_regression_fixtures_when_available():
    manifest = _load("real_manifest.json")
    fixtures = [
        entry for entry in manifest["fixtures"] if entry.get("kind") == "bku_umum_arkas"
    ]
    if not fixtures or not all((ROOT / entry["path"]).is_file() for entry in fixtures):
        pytest.skip("BLOCKED: local BKU Umum reference fixtures not available")

    config = load_config()
    for entry in fixtures:
        parsed = parse_pdf(ROOT / entry["path"])
        dataset = normalize_bku(parsed, config)
        assert len(dataset.detail_rows) == len(parsed.raw_rows)
        assert len(dataset.row_links) == len(parsed.raw_rows)
        assert len({row["source_sequence"] for row in dataset.detail_rows}) == len(
            parsed.raw_rows
        )
        assert len({group["group_key"] for group in dataset.master_groups}) == len(
            dataset.master_groups
        )
        assert sum(row["amount_in_rp"] or 0 for row in dataset.detail_rows) == (
            parsed.expected_totals["total_in"]
        )
        assert sum(row["amount_out_rp"] or 0 for row in dataset.detail_rows) == (
            parsed.expected_totals["total_out"]
        )
        assert all(
            row["source_ref"]["source_sha256"] == parsed.source_sha256
            for row in dataset.detail_rows
        )
