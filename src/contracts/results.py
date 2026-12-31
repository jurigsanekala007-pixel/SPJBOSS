from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.contracts.findings import Finding
from src.schemas import ValidationStatus


@dataclass(slots=True)
class ParseResult:
    source_sha256: str
    parser_version: str
    metadata: dict[str, Any]
    raw_rows: list[dict[str, Any]]
    expected_totals: dict[str, int]
    parse_warnings: list[Finding]
    dropped_rows: list[dict[str, Any]]
    page_count: int
    processing_context: dict[str, Any]


@dataclass(slots=True)
class NormalizedDataset:
    detail_rows: list[dict[str, Any]]
    master_groups: list[dict[str, Any]]
    account_rows: list[dict[str, Any]]
    tax_controls: list[dict[str, Any]]
    row_links: list[dict[str, Any]]
    normalization_warnings: list[Finding]
    metric_definitions_version: str


@dataclass(slots=True)
class ValidationResult:
    status: ValidationStatus
    findings: list[Finding]
    summary: dict[str, Any]
    reconciliation_summary: dict[str, Any]
    blocking_codes: list[str]
    rules_hash: str
    validation_scope: list[str]


@dataclass(slots=True)
class RunResult:
    source_sha256: str
    parser_version: str
    rules_hash: str
    metadata: dict[str, Any]
    summary: dict[str, Any]
    document_id: int | None = None
    processing_run_id: int | None = None
    normalized_data: NormalizedDataset | None = None
    validation_result: ValidationResult | None = None
    export_status: str | None = None
    warnings: list[Finding] = field(default_factory=list)
    errors: list[Finding] = field(default_factory=list)
    output_refs: list[str] = field(default_factory=list)
    processed_at: str | None = None
