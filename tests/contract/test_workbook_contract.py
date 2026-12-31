from pathlib import Path

import pytest

from src.exporters import (
    DETAIL_COLUMNS,
    FINDING_COLUMNS,
    ExportGateError,
    export_workbook,
    load_workbook_contract,
)
from src.pipeline import process_pdf

ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC = ROOT / "tests" / "fixtures" / "synthetic"


def _process(name: str, tmp_path: Path):
    return process_pdf(
        SYNTHETIC / name,
        db_path=None,
        export_dir=tmp_path / "exports",
    )


def test_workbook_has_nine_contract_sheets_and_numeric_values(tmp_path):
    result = _process("synthetic_valid_single.pdf", tmp_path)
    path = Path(result.output_refs[0])
    workbook = load_workbook_contract(path)

    assert workbook.sheetnames == [
        "Metadata",
        "Ringkasan",
        "Rekonsiliasi",
        "Detail",
        "Grup",
        "Akun",
        "Pajak",
        "RowLinks",
        "Temuan",
    ]

    metadata = {row[0].value: row[1].value for row in workbook["Metadata"].iter_rows(min_row=2)}
    assert metadata["output_label"] == "DRAFT_DEBUG"
    assert metadata["source_sha256"] == result.source_sha256
    assert metadata["rules_hash"] == result.rules_hash
    assert metadata["validation_status"] == "PASS"
    assert metadata["exporter_version"]

    detail = workbook["Detail"]
    headers = [cell.value for cell in detail[1]]
    assert headers == DETAIL_COLUMNS
    assert detail.max_row == 7
    amount_in_index = headers.index("amount_in_rp") + 1
    amount_out_index = headers.index("amount_out_rp") + 1
    assert detail.cell(row=4, column=amount_in_index).value == 1_000_000
    assert isinstance(detail.cell(row=4, column=amount_in_index).value, int)
    assert detail.cell(row=5, column=amount_out_index).value == 250_000
    assert isinstance(detail.cell(row=5, column=amount_out_index).value, int)

    findings = workbook["Temuan"]
    assert [cell.value for cell in findings[1]] == FINDING_COLUMNS


def test_workbook_escapes_formula_strings_without_turning_numbers_into_text(tmp_path):
    result = _process("synthetic_anomaly.pdf", tmp_path)
    workbook = load_workbook_contract(result.output_refs[0])

    formula_like = []
    formula_cells = []
    for worksheet in workbook.worksheets:
        for row in worksheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    formula_cells.append((worksheet.title, cell.coordinate, cell.value))
                if isinstance(cell.value, str) and cell.value.startswith("'"):
                    formula_like.append((worksheet.title, cell.coordinate, cell.value))

    assert formula_cells == []
    assert any("=SUM(A1:A2)" in value for _, _, value in formula_like)

    detail = workbook["Detail"]
    headers = [cell.value for cell in detail[1]]
    description_index = headers.index("description") + 1
    for row in range(2, detail.max_row + 1):
        value = detail.cell(row=row, column=description_index).value
        if isinstance(value, str) and "SUM" in value:
            assert value.startswith("'=")

    amount_index = headers.index("amount_in_rp") + 1
    dual_row = next(
        row
        for row in range(2, detail.max_row + 1)
        if detail.cell(row=row, column=headers.index("source_sequence") + 1).value == 7
    )
    assert detail.cell(row=dual_row, column=amount_index).data_type == "n"


def test_final_workbook_requires_gate_and_workflow_verification(tmp_path):
    failed = _process("synthetic_columns_7.pdf", tmp_path)
    with pytest.raises(ExportGateError):
        export_workbook(failed, tmp_path / "final-fail.xlsx", final=True, verified=True)

    warned = _process("synthetic_anomaly.pdf", tmp_path)
    with pytest.raises(ExportGateError):
        export_workbook(warned, tmp_path / "final-warn.xlsx", final=True, verified=True)

    passed = _process("synthetic_valid_single.pdf", tmp_path)
    with pytest.raises(ExportGateError):
        export_workbook(passed, tmp_path / "final-no-workflow.xlsx", final=True, verified=False)

    final_path = export_workbook(
        passed,
        tmp_path / "final-pass.xlsx",
        final=True,
        verified=True,
    )
    workbook = load_workbook_contract(final_path)
    metadata = {row[0].value: row[1].value for row in workbook["Metadata"].iter_rows(min_row=2)}
    assert metadata["output_label"] == "FINAL_TERVERIFIKASI"
