import json
from pathlib import Path

import pytest

from cli import main as cli_main
from src.archive import verify_archive_bundle
from src.pipeline import process_pdf
from src.storage_sqlite import list_documents
from src.workbench import build_workbench, filter_details, group_drilldown

ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC = ROOT / "tests" / "fixtures" / "synthetic"


def test_pipeline_pass_persists_exports_and_verifies_archive(tmp_path):
    pdf = SYNTHETIC / "synthetic_valid_single.pdf"
    result = process_pdf(
        pdf,
        db_path=tmp_path / "registry.sqlite",
        export_dir=tmp_path / "exports",
        archive_dir=tmp_path / "archives",
        actor="tester",
    )

    assert result.validation_result.status.value == "PASS"
    assert result.document_id == 1
    assert result.processing_run_id is None
    assert result.export_status == "DRAFT_EXPORTED_AND_ARCHIVED"
    assert result.processed_at

    workbook = Path(result.output_refs[0])
    archive = Path(result.output_refs[1])
    assert workbook.is_file() and workbook.suffix == ".xlsx"
    assert archive.is_file() and archive.suffix == ".zip"

    verified = verify_archive_bundle(archive)
    assert verified["file_count"] >= 3
    assert verified["manifest"]["validation_status"] == "PASS"
    assert verified["manifest"]["rules_hash"] == result.rules_hash
    assert any(entry["role"] == "SOURCE" for entry in verified["manifest"]["files"])
    assert any(entry["role"] == "REPORT" for entry in verified["manifest"]["files"])

    documents = list_documents(tmp_path / "registry.sqlite")
    assert len(documents) == 1
    assert documents[0]["status_validasi"] == "PASS"
    assert documents[0]["saldo_akhir"] == 750_000

    again = process_pdf(
        pdf,
        db_path=tmp_path / "registry.sqlite",
        export_dir=tmp_path / "exports",
    )
    assert again.document_id == result.document_id
    assert len(list_documents(tmp_path / "registry.sqlite")) == 1


def test_pipeline_warn_and_fail_keep_draft_outputs_but_block_final_gate(tmp_path):
    warn_result = process_pdf(
        SYNTHETIC / "synthetic_anomaly.pdf",
        db_path=tmp_path / "warn.sqlite",
        export_dir=tmp_path / "warn-export",
    )
    assert warn_result.validation_result.status.value == "WARN"
    assert warn_result.export_status == "DRAFT_EXPORTED"
    assert warn_result.summary["final_output_gate"]["final_output_allowed"] is False

    fail_result = process_pdf(
        SYNTHETIC / "synthetic_columns_7.pdf",
        db_path=tmp_path / "fail.sqlite",
        export_dir=tmp_path / "fail-export",
    )
    assert fail_result.validation_result.status.value == "FAIL"
    assert fail_result.export_status == "DRAFT_EXPORTED"
    assert fail_result.errors
    assert fail_result.summary["final_output_gate"]["decision"] == "BLOCKED_FAIL"


def test_workbench_is_read_model_from_same_result_without_recalculation(tmp_path):
    result = process_pdf(
        SYNTHETIC / "synthetic_edge_rows.pdf",
        db_path=None,
        export_dir=tmp_path / "wb",
    )
    workbench = build_workbench(result)

    assert workbench["available"] is True
    assert workbench["summary"] is result.validation_result.summary
    assert workbench["reconciliation_summary"] is result.validation_result.reconciliation_summary
    assert len(workbench["details"]) == 11
    assert len(workbench["findings"]) == len(result.validation_result.findings)

    expenses = filter_details(workbench, entry_type="BELANJA")
    assert expenses
    assert all(row["entry_type"] == "BELANJA" for row in expenses)

    review_rows = filter_details(workbench, needs_review=True)
    assert review_rows
    assert all(row["needs_review"] is True for row in review_rows)

    group_key = result.normalized_data.detail_rows[8]["group_key"]
    drilldown = group_drilldown(workbench, group_key)
    assert drilldown is not None
    assert drilldown["group"]["group_key"] == group_key
    assert len(drilldown["details"]) == 2
    assert group_drilldown(workbench, "TIDAK-ADA") is None


def test_cli_pass_warn_fail_and_parser_error(tmp_path, capsys):
    db = tmp_path / "cli.sqlite"
    exports = tmp_path / "exports"

    exit_code = cli_main(
        [
            str(SYNTHETIC / "synthetic_valid_single.pdf"),
            "--db",
            str(db),
            "--export-dir",
            str(exports),
        ]
    )
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "status=PASS" in out
    assert "DRAFT_EXPORTED" in out

    exit_code = cli_main(
        [
            str(SYNTHETIC / "synthetic_anomaly.pdf"),
            "--db",
            str(db),
            "--export-dir",
            str(exports),
            "--no-db",
        ]
    )
    assert exit_code == 0
    assert "status=WARN" in capsys.readouterr().out

    exit_code = cli_main(
        [
            str(SYNTHETIC / "synthetic_columns_7.pdf"),
            "--no-db",
            "--no-export",
        ]
    )
    assert exit_code == 1
    assert "status=FAIL" in capsys.readouterr().out

    exit_code = cli_main(
        [
            str(SYNTHETIC / "malformed_not_pdf.pdf"),
            "--no-db",
            "--no-export",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "BR-IMP-001" in captured.err


def test_cli_json_output_is_serializable(tmp_path, capsys):
    exit_code = cli_main(
        [
            str(SYNTHETIC / "synthetic_valid_single.pdf"),
            "--no-db",
            "--no-export",
            "--json",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["source_sha256"]
    assert payload["validation_result"]["status"] == "PASS"
    assert payload["summary"]["total_penerimaan"] == 1_000_000
