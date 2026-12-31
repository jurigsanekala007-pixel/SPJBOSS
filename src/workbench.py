from __future__ import annotations

from typing import Any

from src.contracts import RunResult

WORKBENCH_VERSION = "0.1.0-baseline"


def _finding_dict(finding: Any) -> dict[str, Any]:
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


def build_workbench(run_result: RunResult) -> dict[str, Any]:
    normalized = run_result.normalized_data
    validation = run_result.validation_result
    if normalized is None or validation is None:
        return {
            "workbench_version": WORKBENCH_VERSION,
            "available": False,
            "summary": run_result.summary,
            "findings": [],
            "groups": [],
            "details": [],
            "account_rows": [],
            "tax_controls": [],
        }

    return {
        "workbench_version": WORKBENCH_VERSION,
        "available": True,
        "source_sha256": run_result.source_sha256,
        "rules_hash": run_result.rules_hash,
        "processed_at": run_result.processed_at,
        "summary": validation.summary,
        "reconciliation_summary": validation.reconciliation_summary,
        "validation_status": validation.status.value,
        "validation_scope": list(validation.validation_scope),
        "findings": [_finding_dict(finding) for finding in validation.findings],
        "groups": list(normalized.master_groups),
        "details": list(normalized.detail_rows),
        "account_rows": list(normalized.account_rows),
        "tax_controls": list(normalized.tax_controls),
        "row_links": list(normalized.row_links),
        "filters": {
            "entry_types": sorted({row["entry_type"] for row in normalized.detail_rows}),
            "group_categories": sorted({group["category"] for group in normalized.master_groups if group.get("category")}),
            "finding_codes": sorted({finding.code for finding in validation.findings}),
        },
    }


def filter_details(
    workbench: dict[str, Any],
    *,
    entry_type: str | None = None,
    group_key: str | None = None,
    needs_review: bool | None = None,
    search: str | None = None,
) -> list[dict[str, Any]]:
    rows = list(workbench.get("details", []))
    if entry_type:
        rows = [row for row in rows if row.get("entry_type") == entry_type]
    if group_key:
        rows = [row for row in rows if row.get("group_key") == group_key]
    if needs_review is not None:
        rows = [row for row in rows if bool(row.get("needs_review")) == needs_review]
    if search:
        needle = search.casefold()
        rows = [
            row
            for row in rows
            if needle in str(row.get("description") or "").casefold()
            or needle in str(row.get("receipt_number_raw") or "").casefold()
            or needle in str(row.get("account_code") or "").casefold()
        ]
    return rows


def group_drilldown(workbench: dict[str, Any], group_key: str) -> dict[str, Any] | None:
    group = next(
        (item for item in workbench.get("groups", []) if item.get("group_key") == group_key),
        None,
    )
    if group is None:
        return None
    details = [
        row for row in workbench.get("details", []) if row.get("group_key") == group_key
    ]
    accounts = [
        row for row in workbench.get("account_rows", []) if row.get("group_key") == group_key
    ]
    taxes = [
        row for row in workbench.get("tax_controls", []) if row.get("group_key") == group_key
    ]
    return {
        "group": group,
        "details": details,
        "account_rows": accounts,
        "tax_controls": taxes,
    }


def finding_table(workbench: dict[str, Any]) -> list[dict[str, Any]]:
    return list(workbench.get("findings", []))
