from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from src.contracts import RunResult

EXPORTER_VERSION = "0.1.0-baseline"
FORMULA_TRIGGER_RE = re.compile(r"^[\s\x00-\x1f]*([=+\-@])")

DETAIL_COLUMNS = [
    "source_sequence",
    "line_sequence",
    "group_key",
    "transaction_date",
    "date_source",
    "receipt_number_raw",
    "entry_type",
    "classification_reason",
    "tax_type_code",
    "tax_event_type",
    "activity_code",
    "account_code",
    "account_code_status",
    "description",
    "amount_in_rp",
    "amount_out_rp",
    "balance_source_rp",
    "is_continuation",
    "parse_status",
    "row_fingerprint",
]

GROUP_COLUMNS = [
    "group_key",
    "legacy_id_grup",
    "receipt_number",
    "group_date",
    "category",
    "description_main",
    "group_status",
    "entry_types",
    "line_count",
    "financial_line_count",
    "line_keys",
    "source_sequences",
    "amount_in_rp",
    "amount_out_rp",
    "net_amount_rp",
    "has_dual_side",
    "needs_review",
    "is_bukti_group",
]

ACCOUNT_COLUMNS = [
    "account_key",
    "group_key",
    "account_code",
    "activity_code",
    "allocated_amount_rp",
    "amount_in_rp",
    "amount_out_rp",
    "line_keys",
    "line_sequences",
    "source_sequences",
    "code_status",
    "allocation_note",
]

TAX_COLUMNS = [
    "tax_control_key",
    "tax_key",
    "group_key",
    "line_key",
    "source_sequence",
    "transaction_date",
    "period",
    "event_period",
    "tax_type_code",
    "event_type",
    "amount_rp",
    "amount_in_rp",
    "amount_out_rp",
    "description",
    "pair_key",
    "pair_status",
    "paired_source_sequences",
    "difference_rp",
    "pairing_policy",
    "review_required",
]

FINDING_COLUMNS = [
    "code",
    "severity",
    "stage",
    "message",
    "source_ref",
    "entity_ref",
    "observed_value",
    "expected_value",
    "difference_value",
    "rules_hash",
    "created_at",
]

LINK_COLUMNS = [
    "source_sequence",
    "line_key",
    "group_key",
    "detail_key",
    "line_sequence",
    "parse_status",
    "is_continuation",
    "entry_type",
    "inherited_fields",
    "row_fingerprint",
]


class ExportGateError(PermissionError):
    pass


def _json_value(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def safe_cell_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, (dict, list, tuple)):
        text = _json_value(value)
    else:
        text = str(value)

    if FORMULA_TRIGGER_RE.match(text):
        return "'" + text
    return text


def _finding_row(finding: Any) -> dict[str, Any]:
    if hasattr(finding, "__dataclass_fields__"):
        return {
            "code": finding.code,
            "severity": finding.severity.value if hasattr(finding.severity, "value") else finding.severity,
            "stage": finding.stage.value if hasattr(finding.stage, "value") else finding.stage,
            "message": finding.message,
            "source_ref": finding.source_ref,
            "entity_ref": finding.entity_ref,
            "observed_value": finding.observed_value,
            "expected_value": finding.expected_value,
            "difference_value": finding.difference_value,
            "rules_hash": finding.rules_hash,
            "created_at": finding.created_at,
        }
    return dict(finding)


def _write_table(worksheet: Any, columns: list[str], rows: list[dict[str, Any]]) -> None:
    worksheet.append(columns)
    for cell in worksheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        worksheet.append([safe_cell_value(row.get(column)) for column in columns])
    worksheet.freeze_panes = "A2"
    for index, column in enumerate(columns, start=1):
        max_length = len(column)
        for row in rows[:200]:
            value = row.get(column)
            if value is not None:
                max_length = max(max_length, min(60, len(str(value))))
        worksheet.column_dimensions[get_column_letter(index)].width = min(48, max(10, max_length + 2))


def _write_key_value(worksheet: Any, data: dict[str, Any]) -> None:
    worksheet.append(["key", "value"])
    for cell in worksheet[1]:
        cell.font = Font(bold=True)
    for key, value in data.items():
        worksheet.append([safe_cell_value(key), safe_cell_value(value)])
    worksheet.freeze_panes = "A2"
    worksheet.column_dimensions["A"].width = 34
    worksheet.column_dimensions["B"].width = 80


def _gate_allows_final(run_result: RunResult, *, verified: bool) -> None:
    validation = run_result.validation_result
    if validation is None:
        raise ExportGateError("Hasil validasi tidak tersedia; export final ditolak")
    gate = validation.summary.get("final_output_gate", {})
    if validation.status.value == "FAIL" or not gate.get("final_output_allowed", False):
        raise ExportGateError(
            "Export final ditolak oleh validation gate: "
            f"{validation.status.value} / {gate.get('decision')}"
        )
    if not verified:
        raise ExportGateError(
            "Export final terverifikasi memerlukan status workflow TERVERIFIKASI; "
            "gunakan export DRAFT_DEBUG untuk kebutuhan diagnostik"
        )


def build_workbook(
    run_result: RunResult,
    *,
    final: bool = False,
    verified: bool = False,
) -> Workbook:
    if final:
        _gate_allows_final(run_result, verified=verified)

    normalized = run_result.normalized_data
    validation = run_result.validation_result
    summary = run_result.summary or {}
    reconciliation = validation.reconciliation_summary if validation else {}
    output_label = "FINAL_TERVERIFIKASI" if final and verified else "DRAFT_DEBUG"

    workbook = Workbook()
    metadata_sheet = workbook.active
    metadata_sheet.title = "Metadata"
    _write_key_value(
        metadata_sheet,
        {
            "output_label": output_label,
            "exporter_version": EXPORTER_VERSION,
            "metric_definitions_version": summary.get("metric_definitions_version"),
            "source_sha256": run_result.source_sha256,
            "parser_version": run_result.parser_version,
            "rules_hash": run_result.rules_hash,
            "processed_at": run_result.processed_at,
            "document_id": run_result.document_id,
            "processing_run_id": run_result.processing_run_id,
            "validation_status": validation.status.value if validation else "NOT_VALIDATED",
            "validation_scope": validation.validation_scope if validation else [],
            "export_status": run_result.export_status,
            "source_metadata": run_result.metadata,
            "final_gate": summary.get("final_output_gate"),
        },
    )

    summary_sheet = workbook.create_sheet("Ringkasan")
    _write_key_value(summary_sheet, summary)

    reconciliation_sheet = workbook.create_sheet("Rekonsiliasi")
    _write_key_value(reconciliation_sheet, reconciliation)

    if normalized is not None:
        detail_sheet = workbook.create_sheet("Detail")
        _write_table(detail_sheet, DETAIL_COLUMNS, normalized.detail_rows)

        group_sheet = workbook.create_sheet("Grup")
        _write_table(group_sheet, GROUP_COLUMNS, normalized.master_groups)

        account_sheet = workbook.create_sheet("Akun")
        _write_table(account_sheet, ACCOUNT_COLUMNS, normalized.account_rows)

        tax_sheet = workbook.create_sheet("Pajak")
        _write_table(tax_sheet, TAX_COLUMNS, normalized.tax_controls)

        links_sheet = workbook.create_sheet("RowLinks")
        _write_table(links_sheet, LINK_COLUMNS, normalized.row_links)

    findings_sheet = workbook.create_sheet("Temuan")
    findings = validation.findings if validation else run_result.warnings + run_result.errors
    _write_table(findings_sheet, FINDING_COLUMNS, [_finding_row(f) for f in findings])

    return workbook


def export_workbook(
    run_result: RunResult,
    output_path: str | Path,
    *,
    final: bool = False,
    verified: bool = False,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = build_workbook(run_result, final=final, verified=verified)
    workbook.save(path)
    return path


def load_workbook_contract(path: str | Path):
    return load_workbook(path, data_only=False)
