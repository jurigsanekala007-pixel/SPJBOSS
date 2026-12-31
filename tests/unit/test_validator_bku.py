import copy
import json
from pathlib import Path

import pytest

from src.config_loader import load_config, rules_hash
from src.contracts import NormalizedDataset, ParseResult, ValidationResult
from src.normalizer_bku import normalize_bku
from src.parser_pdf import parse_pdf
from src.schemas import FindingStage, Severity, ValidationStatus
from src.validator import VALIDATOR_VERSION, validate, validate_bku

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures"
SYNTHETIC_DIR = FIXTURE_DIR / "synthetic"


def _load(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _synthetic(name: str) -> Path:
    return SYNTHETIC_DIR / name


def _validate_file(name: str, config: dict | None = None) -> ValidationResult:
    parsed = parse_pdf(_synthetic(name))
    normalized = normalize_bku(parsed, config)
    return validate_bku(parsed, normalized, config)


def _codes(result: ValidationResult) -> list[str]:
    return [finding.code for finding in result.findings]


def _validator_codes(result: ValidationResult) -> list[str]:
    return [
        finding.code
        for finding in result.findings
        if finding.stage == FindingStage.VALIDATOR
    ]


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
    expected_totals: dict | None = None,
) -> ParseResult:
    meta = {
        "bulan": "AGUSTUS",
        "tahun": 2026,
        "period": "2026-08",
        "npsn": "99999999",
        "nama_sekolah": "SD CONTOH NEGERI 1",
        "sumber_dana": "BOSP Reguler Perubahan",
        "saldo_buku_akhir": None,
        "saldo_bank": None,
        "saldo_tunai": None,
    }
    if metadata:
        meta.update(metadata)
    config = load_config()
    return ParseResult(
        source_sha256="a" * 64,
        parser_version="0.1.0-baseline",
        metadata=meta,
        raw_rows=rows,
        expected_totals=expected_totals or {},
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


def _validate_rows(rows: list[dict], **kwargs) -> ValidationResult:
    parsed = _parse_result(rows, **kwargs)
    normalized = normalize_bku(parsed)
    return validate_bku(parsed, normalized)


def test_valid_single_has_exact_metrics_and_passes():
    result = _validate_file("synthetic_valid_single.pdf")

    assert isinstance(result, ValidationResult)
    assert validate is validate_bku
    assert result.status == ValidationStatus.PASS
    assert result.blocking_codes == []
    assert result.rules_hash == rules_hash(load_config())
    assert "RUNNING_BALANCE" in result.validation_scope
    assert "RECONCILIATION_COMPONENTS" in result.validation_scope

    summary = result.summary
    reconciliation = result.reconciliation_summary
    assert summary["validator_version"] == VALIDATOR_VERSION
    assert summary["row_count"] == 6
    assert summary["group_count"] == 6
    assert summary["total_penerimaan"] == 1_000_000
    assert summary["total_pengeluaran"] == 250_000
    assert summary["saldo_awal_total"] == 0
    assert summary["saldo_akhir"] == 750_000
    assert summary["saldo_akhir_hitung_rp"] == 750_000
    assert summary["penerimaan_murni"] == 1_000_000
    assert summary["penerimaan_transaksi"] == 1_000_000
    assert summary["belanja_murni"] == 250_000
    assert summary["belanja_bpu_murni"] == 250_000
    assert summary["pajak_terima"] == 0
    assert summary["pajak_terima_total"] == 0
    assert summary["metric_status"] == "KNOWN"

    assert summary["penerimaan_murni"] <= summary["penerimaan_transaksi"]
    for key in (
        "total_penerimaan",
        "total_pengeluaran",
        "saldo_akhir",
        "belanja_bpu_murni",
    ):
        assert summary[key] == reconciliation[key]

    assert reconciliation["difference_in_rp"] == 0
    assert reconciliation["difference_out_rp"] == 0
    assert reconciliation["internal_difference_in_rp"] == 0
    assert reconciliation["internal_difference_out_rp"] == 0
    assert reconciliation["closing_formula_rp"] == 750_000
    assert reconciliation["closing_difference_rp"] == 0
    assert result.summary["checks"]["running_balance"]["status"] == "PASS"
    assert result.summary["checks"]["footer"]["status"] == "PASS"
    assert result.summary["final_output_gate"] == {
        "final_output_allowed": True,
        "decision": "PASS_TO_REVIEW",
        "blocking_codes": [],
        "warn_final_policy": "TBD",
        "note": "PASS bukan persetujuan workflow atau jaminan audit.",
    }

    validator_findings = [
        finding for finding in result.findings if finding.stage == FindingStage.VALIDATOR
    ]
    assert {finding.code for finding in validator_findings} == {
        "BR-TRX-005",
        "BR-TAX-002",
    }
    assert all(finding.severity == Severity.INFO for finding in validator_findings)
    assert all(finding.rules_hash == result.rules_hash for finding in validator_findings)


def test_opening_balance_from_balance_column_is_not_transaction_income():
    result = _validate_file("synthetic_opening_positive.pdf")

    assert result.status == ValidationStatus.PASS
    summary = result.summary
    assert summary["saldo_awal_total"] == 150_000
    assert summary["saldo_awal_basis"] == "BALANCE_COLUMN_SUM"
    assert summary["total_penerimaan"] == 0
    assert summary["penerimaan_transaksi"] == 0
    assert summary["penerimaan_murni"] == 0
    assert summary["total_pengeluaran"] == 50_000
    assert summary["saldo_akhir"] == 100_000
    assert summary["saldo_akhir_hitung_rp"] == 100_000
    assert result.reconciliation_summary["closing_formula_rp"] == 100_000


def test_multipage_and_reordered_have_same_validation_metrics():
    normal = _validate_file("synthetic_multipage.pdf")
    reordered = _validate_file("synthetic_header_reordered.pdf")

    assert normal.status == reordered.status == ValidationStatus.PASS
    keys = (
        "total_penerimaan",
        "total_pengeluaran",
        "saldo_awal_total",
        "saldo_akhir",
        "saldo_akhir_hitung_rp",
        "penerimaan_murni",
        "penerimaan_transaksi",
        "belanja_murni",
        "belanja_bpu_murni",
    )
    for key in keys:
        assert normal.summary[key] == reordered.summary[key]
        assert normal.reconciliation_summary[key] == reordered.reconciliation_summary[key]
    assert normal.summary["checks"]["running_balance"]["checked_rows"] == 19
    assert normal.summary["checks"]["running_balance"]["mismatch_count"] == 0


def test_edge_negative_corrections_balances_and_footer_difference_are_exact():
    result = _validate_file("synthetic_edge_rows.pdf")

    assert result.status == ValidationStatus.FAIL
    assert {
        "BR-BAL-004",
        "BR-BAL-005",
        "BR-REC-001",
        "BR-REC-002",
    } <= set(_codes(result))

    summary = result.summary
    assert summary["saldo_awal_total"] == 150_000
    assert summary["total_penerimaan"] == 20_000
    assert summary["total_pengeluaran"] == 15_000
    assert summary["penerimaan_murni"] == 25_000
    assert summary["penerimaan_transaksi"] == 20_000
    assert summary["belanja_murni"] == 20_000
    assert summary["belanja_bpu_murni"] == 10_000
    assert summary["saldo_akhir"] == 155_000
    assert summary["saldo_akhir_hitung_rp"] == 155_000

    assert result.reconciliation_summary["difference_in_rp"] == 5_000
    assert result.reconciliation_summary["difference_out_rp"] == 5_000
    assert result.reconciliation_summary["closing_difference_rp"] == 0

    footer_in = next(
        finding
        for finding in result.findings
        if finding.code == "BR-BAL-004" and finding.stage == FindingStage.VALIDATOR
    )
    assert footer_in.difference_value == -5_000
    assert footer_in.observed_value == {
        "total_penerimaan_hitung_rp": 20_000,
        "total_penerimaan_footer_rp": 25_000,
    }
    footer_out = next(
        finding
        for finding in result.findings
        if finding.code == "BR-BAL-005" and finding.stage == FindingStage.VALIDATOR
    )
    assert footer_out.difference_value == -5_000
    assert footer_out.observed_value == {
        "total_pengeluaran_hitung_rp": 15_000,
        "total_pengeluaran_footer_rp": 20_000,
    }

    assert not any(code == "BR-TRX-011" for code in _validator_codes(result))
    assert "BR-IMP-006" in _codes(result)


def test_anomaly_has_duplicate_gap_date_code_and_row_side_warnings():
    result = _validate_file("synthetic_anomaly.pdf")

    assert result.status == ValidationStatus.WARN
    assert result.blocking_codes == []
    assert result.summary["final_output_gate"]["final_output_allowed"] is False
    assert result.summary["final_output_gate"]["decision"] == "HELD_WARN_POLICY_TBD"
    codes = _codes(result)
    assert codes.count("BR-TRX-012") == 2
    assert "BR-TRX-004" in codes
    assert "BR-TRX-010" in codes
    assert "BR-DUP-002" in codes
    assert "BR-DUP-003" in codes

    gap = next(
        finding
        for finding in result.findings
        if finding.code == "BR-DUP-003" and finding.stage == FindingStage.VALIDATOR
    )
    assert gap.observed_value == {"missing_numbers": [2, 7]}

    duplicate = next(
        finding
        for finding in result.findings
        if finding.code == "BR-DUP-002" and finding.stage == FindingStage.VALIDATOR
    )
    assert duplicate.observed_value["source_sequences"] == [2, 3]
    assert duplicate.observed_value["category"] == "PENERIMAAN"

    summary = result.summary
    assert summary["total_penerimaan"] == 1_050_000
    assert summary["total_pengeluaran"] == 350_000
    assert summary["penerimaan_murni"] == 1_000_000
    assert summary["penerimaan_transaksi"] == 1_050_000
    assert summary["belanja_murni"] == 325_000
    assert summary["belanja_bpu_murni"] == 325_000
    assert summary["saldo_akhir"] == 700_000
    assert summary["saldo_akhir_hitung_rp"] == 700_000
    assert result.reconciliation_summary["difference_in_rp"] == 0
    assert result.reconciliation_summary["difference_out_rp"] == 0


def test_tax_cross_period_keeps_period_and_conservative_pairing():
    result = _validate_file("synthetic_tax_cross_period.pdf")

    assert result.status == ValidationStatus.WARN
    date_findings = [
        finding
        for finding in result.findings
        if finding.code == "BR-TRX-010" and finding.stage == FindingStage.VALIDATOR
    ]
    assert [finding.observed_value for finding in date_findings] == [
        "2026-09-02",
    ]

    summary = result.summary
    assert summary["belanja_murni"] == 111_000
    assert summary["pajak_setor"] == 64_000
    assert summary["pajak_setor_total"] == 64_000
    assert summary["pajak_terima"] == 0
    assert summary["pajak_terima_total"] == 0
    assert summary["checks"]["tax_pairing"]["status"] == "NOT_CHECKED"
    assert summary["checks"]["tax_pairing"]["policy"] == "TBD"
    assert "BR-TAX-007" not in _codes(result)
    assert all(
        finding.code != "BR-TAX-002" or finding.severity == Severity.INFO
        for finding in result.findings
    )


def test_columns_seven_and_broken_table_are_not_silently_accepted():
    columns = _validate_file("synthetic_columns_7.pdf")
    assert columns.status == ValidationStatus.FAIL
    assert "BR-BAL-001" in columns.blocking_codes
    assert "BR-BAL-006" in columns.blocking_codes
    assert columns.summary["final_output_gate"]["final_output_allowed"] is False
    assert columns.summary["final_output_gate"]["decision"] == "BLOCKED_FAIL"
    assert columns.summary["saldo_akhir"] == 0
    assert columns.summary["saldo_akhir_hitung_rp"] == -1_500_000
    assert columns.reconciliation_summary["closing_difference_rp"] == 1_500_000

    broken = _validate_file("malformed_broken_table.pdf")
    assert broken.status == ValidationStatus.WARN
    assert "BR-IMP-009" in _codes(broken)
    assert "BR-BAL-007" in _codes(broken)
    assert broken.summary["checks"]["footer"]["status"] == "WARNING"
    assert broken.summary["saldo_akhir"] == 750_000
    assert broken.summary["saldo_akhir_hitung_rp"] == 750_000


def test_one_rupiah_balance_difference_is_reported_exactly():
    rows = [
        _row(
            1,
            date="2026-08-01",
            date_raw="01-08-2026",
            uraian="Saldo Bank",
            saldo_raw="100.000",
            saldo_rp=100_000,
        ),
        _row(
            2,
            date="2026-08-02",
            date_raw="02-08-2026",
            bukti="BPU001",
            rekening="5.1.02.01.01.0025",
            uraian="Belanja satu",
            amount_out_raw="10.000",
            amount_out_rp=10_000,
            saldo_raw="89.999",
            saldo_rp=89_999,
        ),
    ]
    parsed = _parse_result(
        rows,
        expected_totals={
            "total_in": 0,
            "total_out": 10_000,
            "saldo_akhir": 89_999,
        },
    )
    result = validate_bku(parsed, normalize_bku(parsed))

    assert result.status == ValidationStatus.FAIL
    balance = next(
        finding
        for finding in result.findings
        if finding.code == "BR-BAL-001" and finding.stage == FindingStage.VALIDATOR
    )
    assert balance.difference_value == -1
    assert balance.observed_value["saldo_sumber_rp"] == 89_999
    assert balance.observed_value["saldo_hitung_rp"] == 90_000
    closing = next(
        finding
        for finding in result.findings
        if finding.code == "BR-BAL-006" and finding.stage == FindingStage.VALIDATOR
    )
    assert closing.difference_value == -1


def test_configured_blocking_code_changes_status_and_rules_hash():
    parsed = parse_pdf(_synthetic("synthetic_anomaly.pdf"))
    normalized = normalize_bku(parsed)
    baseline = validate_bku(parsed, normalized)
    assert baseline.status == ValidationStatus.WARN

    config = copy.deepcopy(load_config())
    config["validation"]["blocking_codes"] = ["BR-DUP-003"]
    configured = validate_bku(parsed, normalized, config)

    assert configured.status == ValidationStatus.FAIL
    assert "BR-DUP-003" in configured.blocking_codes
    assert configured.rules_hash == rules_hash(config)
    assert configured.rules_hash != baseline.rules_hash
    assert configured.summary["configured_blocking_codes"] == ["BR-DUP-003"]


def test_cash_subledger_mismatch_is_blocking_when_metadata_complete():
    parsed = parse_pdf(_synthetic("synthetic_valid_single.pdf"))
    parsed.metadata["saldo_bank"] = 1
    parsed.metadata["saldo_tunai"] = 2
    parsed.metadata["saldo_buku_akhir"] = 750_000
    result = validate_bku(parsed, normalize_bku(parsed))

    assert result.status == ValidationStatus.FAIL
    cash = next(
        finding
        for finding in result.findings
        if finding.code == "BR-CASH-001" and finding.stage == FindingStage.VALIDATOR
    )
    assert cash.difference_value == 749_997
    assert result.summary["checks"]["cash_subledger"]["status"] == "FAIL"


def test_previous_period_chain_pass_and_one_rupiah_difference():
    previous = {
        "period": "2026-07",
        "saldo_akhir": 149_999,
        "npsn": "99999999",
        "sumber_dana": "BOSP Reguler Perubahan",
    }
    parsed = parse_pdf(_synthetic("synthetic_opening_positive.pdf"))
    normalized = normalize_bku(parsed)
    mismatch = validate_bku(parsed, normalized, previous_period=previous)

    assert mismatch.status == ValidationStatus.WARN
    chain = next(
        finding
        for finding in mismatch.findings
        if finding.code == "BR-CHAIN-001" and finding.stage == FindingStage.VALIDATOR
    )
    assert chain.difference_value == 1
    assert mismatch.summary["checks"]["previous_period_chain"]["status"] == "WARN"

    previous["saldo_akhir"] = 150_000
    matched = validate_bku(parsed, normalized, previous_period=previous)
    assert matched.status == ValidationStatus.PASS
    assert matched.summary["checks"]["previous_period_chain"]["status"] == "PASS"
    assert "PREVIOUS_PERIOD_CHAIN" in matched.validation_scope


def test_empty_dataset_fails_without_silent_pass():
    parsed = _parse_result([])
    result = validate_bku(parsed, normalize_bku(parsed))

    assert result.status == ValidationStatus.FAIL
    assert "BR-BAL-003" in _codes(result)
    assert "BR-BAL-007" in _codes(result)
    assert result.summary["row_count"] == 0
    assert result.summary["saldo_akhir_hitung_rp"] == 0


def test_validation_metrics_are_deterministic_except_timestamps():
    parsed = parse_pdf(_synthetic("synthetic_anomaly.pdf"))
    first = validate_bku(parsed, normalize_bku(parsed))
    second = validate_bku(parsed, normalize_bku(parsed))

    assert first.status == second.status
    assert first.summary == second.summary
    assert first.reconciliation_summary == second.reconciliation_summary
    assert first.blocking_codes == second.blocking_codes
    assert first.validation_scope == second.validation_scope
    assert [(f.code, f.severity, f.source_ref, f.entity_ref, f.observed_value, f.difference_value)
            for f in first.findings] == [
        (f.code, f.severity, f.source_ref, f.entity_ref, f.observed_value, f.difference_value)
        for f in second.findings
    ]


def test_structural_tax_cash_and_chain_scope_failures_are_reported():
    parsed = parse_pdf(_synthetic("synthetic_valid_single.pdf"))
    normalized = normalize_bku(parsed)

    orphaned = copy.deepcopy(normalized)
    orphaned.detail_rows[0]["group_key"] = "MISSING-GROUP"
    orphan_result = validate_bku(parsed, orphaned)
    assert orphan_result.status == ValidationStatus.FAIL
    assert "BR-TRX-007" in _codes(orphan_result)
    assert "BR-TRX-006" in _codes(orphan_result)

    duplicate_sequence = copy.deepcopy(normalized)
    duplicate_sequence.detail_rows[1]["source_sequence"] = duplicate_sequence.detail_rows[0][
        "source_sequence"
    ]
    sequence_result = validate_bku(parsed, duplicate_sequence)
    assert "BR-TRX-008" in _codes(sequence_result)

    account_mismatch = copy.deepcopy(normalized)
    account_mismatch.account_rows[0]["amount_out_rp"] += 1
    account_result = validate_bku(parsed, account_mismatch)
    assert "BR-REC-003" in _codes(account_result)

    duplicate_group = copy.deepcopy(normalized)
    receipt_groups = [group for group in duplicate_group.master_groups if group["receipt_number"]]
    receipt_groups[1]["receipt_number"] = receipt_groups[0]["receipt_number"]
    receipt_groups[1]["receipt_number_raw"] = receipt_groups[0]["receipt_number"]
    duplicate_group_result = validate_bku(parsed, duplicate_group)
    assert "BR-DUP-005" in _codes(duplicate_group_result)

    tax_orphan = copy.deepcopy(normalized)
    tax_orphan.tax_controls[0]["line_key"] = "MISSING-TAX-LINE"
    tax_result = validate_bku(parsed, tax_orphan)
    assert "BR-TAX-001" in _codes(tax_result)

    parsed_cash = parse_pdf(_synthetic("synthetic_valid_single.pdf"))
    parsed_cash.metadata["saldo_bank"] = 100
    cash_result = validate_bku(parsed_cash, normalize_bku(parsed_cash))
    assert cash_result.status == ValidationStatus.WARN
    assert "BR-CASH-002" in _codes(cash_result)
    assert cash_result.summary["checks"]["cash_subledger"]["status"] == "NOT_CHECKED"

    parsed_chain = parse_pdf(_synthetic("synthetic_opening_positive.pdf"))
    chain_result = validate_bku(
        parsed_chain,
        normalize_bku(parsed_chain),
        previous_period={"period": "2026-06", "saldo_akhir": 150_000},
    )
    assert chain_result.status == ValidationStatus.WARN
    assert "BR-CHAIN-002" in _codes(chain_result)
    assert chain_result.summary["checks"]["previous_period_chain"]["status"] == "NOT_CHECKED"

    edge_parsed = parse_pdf(_synthetic("synthetic_edge_rows.pdf"))
    edge_normalized = normalize_bku(edge_parsed)
    for detail in edge_normalized.detail_rows:
        if detail["source_sequence"] == 7:
            detail["entry_type"] = "BELANJA"
    negative_result = validate_bku(edge_parsed, edge_normalized)
    assert "BR-TRX-011" in _codes(negative_result)
    assert negative_result.status == ValidationStatus.FAIL


def test_golden_real_fixtures_pass_with_component_and_chain_checks():
    manifest = _load("real_manifest.json")
    golden = [entry for entry in manifest["fixtures"] if entry.get("role") == "golden"]
    if not golden or not all((ROOT / entry["path"]).is_file() for entry in golden):
        pytest.skip("BLOCKED: golden local reference fixtures not available")

    config = load_config()
    previous_closing = None
    previous_period = None
    for entry in golden:
        parsed = parse_pdf(ROOT / entry["path"])
        normalized = normalize_bku(parsed, config)
        previous = None
        if previous_closing is not None:
            previous = {
                "period": previous_period,
                "saldo_akhir": previous_closing,
                "npsn": parsed.metadata.get("npsn"),
                "sumber_dana": parsed.metadata.get("sumber_dana"),
                "tahun": parsed.metadata.get("tahun"),
            }
        result = validate_bku(parsed, normalized, config, previous_period=previous)
        expected = entry["expected"]

        assert result.status == ValidationStatus.PASS
        assert result.blocking_codes == []
        assert result.summary["total_penerimaan"] == expected["total_in"]
        assert result.summary["total_pengeluaran"] == expected["total_out"]
        assert result.summary["saldo_akhir"] == expected["saldo_akhir"]
        assert result.summary["saldo_akhir_hitung_rp"] == expected["saldo_akhir"]
        assert result.reconciliation_summary["difference_in_rp"] == 0
        assert result.reconciliation_summary["difference_out_rp"] == 0
        assert result.reconciliation_summary["closing_difference_rp"] == 0
        assert result.summary["checks"]["cash_subledger"]["status"] == "PASS"
        assert result.summary["checks"]["cash_subledger"]["difference_rp"] == 0
        assert result.summary["pajak_terima_total"] == result.summary["pajak_terima"]
        assert result.summary["penerimaan_murni"] <= result.summary["penerimaan_transaksi"]

        if previous is not None:
            assert result.summary["checks"]["previous_period_chain"]["status"] == "PASS"
        previous_closing = result.summary["saldo_akhir"]
        previous_period = parsed.metadata["period"]


def test_all_real_bku_regression_fixtures_have_no_blocking_validation_error():
    manifest = _load("real_manifest.json")
    fixtures = [
        entry for entry in manifest["fixtures"] if entry.get("kind") == "bku_umum_arkas"
    ]
    if not fixtures or not all((ROOT / entry["path"]).is_file() for entry in fixtures):
        pytest.skip("BLOCKED: local BKU Umum reference fixtures not available")

    for entry in fixtures:
        parsed = parse_pdf(ROOT / entry["path"])
        result = validate_bku(parsed, normalize_bku(parsed))
        assert result.status != ValidationStatus.FAIL, (
            entry["path"],
            [(f.code, f.message, f.difference_value) for f in result.findings if f.severity == Severity.ERROR],
        )
        assert result.summary["total_penerimaan"] == sum(
            row["amount_in_rp"] or 0 for row in parsed.raw_rows
        )
        assert result.summary["total_pengeluaran"] == sum(
            row["amount_out_rp"] or 0 for row in parsed.raw_rows
        )
