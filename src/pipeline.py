from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.archive import ArchiveFile, create_archive_bundle, verify_archive_bundle
from src.config_loader import load_config
from src.contracts import RunResult
from src.exporters import ExportGateError, export_workbook
from src.normalizer_bku import normalize_bku
from src.parser_pdf import parse_pdf
from src.storage_sqlite import save_run_result
from src.validator import validate_bku

PIPELINE_VERSION = "0.1.0-baseline"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp() -> str:
    return _utc_now().strftime("%Y%m%d%H%M%S")


def _safe_stem(path: Path) -> str:
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in path.stem)
    return cleaned.strip("_") or "bku"


def process_pdf(
    pdf_path: str | Path,
    config: dict[str, Any] | None = None,
    *,
    db_path: str | Path | None = None,
    export_dir: str | Path | None = None,
    archive_dir: str | Path | None = None,
    previous_period: dict[str, Any] | None = None,
    actor: str | None = None,
) -> RunResult:
    source_path = Path(pdf_path)
    resolved_config = config if config is not None else load_config()
    processed_at = _utc_now().isoformat()

    parsed = parse_pdf(source_path, config=resolved_config)
    normalized = normalize_bku(parsed, resolved_config)
    validation = validate_bku(
        parsed,
        normalized,
        resolved_config,
        previous_period=previous_period,
    )

    result = RunResult(
        source_sha256=parsed.source_sha256,
        parser_version=parsed.parser_version,
        rules_hash=validation.rules_hash,
        metadata=parsed.metadata,
        summary=validation.summary,
        normalized_data=normalized,
        validation_result=validation,
        export_status="NOT_REQUESTED",
        warnings=[
            finding
            for finding in validation.findings
            if finding.severity.value in {"WARNING", "NOT_CHECKED"}
        ],
        errors=[
            finding for finding in validation.findings if finding.severity.value == "ERROR"
        ],
        output_refs=[],
        processed_at=processed_at,
    )

    if db_path is not None:
        document_id = save_run_result(db_path, result, nama_file=source_path.name)
        result.document_id = document_id
        # Tabel processing_runs adalah target F3; registry documents belum menjadi run history.
        result.processing_run_id = None

    should_export = export_dir is not None or archive_dir is not None
    workbook_path: Path | None = None
    if should_export:
        target_export_dir = Path(export_dir) if export_dir is not None else Path(archive_dir) / "artifacts"  # type: ignore[operator]
        workbook_path = target_export_dir / f"DRAFT_DEBUG_{_safe_stem(source_path)}_{_stamp()}.xlsx"
        try:
            export_workbook(result, workbook_path, final=False)
            result.output_refs.append(str(workbook_path))
            result.export_status = "DRAFT_EXPORTED"
        except ExportGateError as exc:
            result.export_status = "FINAL_BLOCKED"
            result.summary["export_gate_error"] = str(exc)

    if archive_dir is not None:
        archive_target = Path(archive_dir) / f"DRAFT_ARCHIVE_{_safe_stem(source_path)}_{_stamp()}.zip"
        archive_files = [
            ArchiveFile(source_path, f"source/{source_path.name}", "SOURCE"),
        ]
        if workbook_path is not None and workbook_path.is_file():
            archive_files.append(
                ArchiveFile(workbook_path, f"exports/{workbook_path.name}", "REPORT")
            )
        archive_result = create_archive_bundle(
            archive_target,
            archive_files,
            metadata={
                "pipeline_version": PIPELINE_VERSION,
                "scope": validation.validation_scope,
                "summary": validation.summary,
                "actor": actor,
            },
            validation_status=validation.status.value,
            rules_hash=validation.rules_hash,
            parser_version=parsed.parser_version,
            final=False,
            actor=actor,
        )
        verified = verify_archive_bundle(archive_target)
        result.output_refs.append(archive_result["archive_path"])
        result.output_refs.append(f"manifest_sha256:{verified['manifest_sha256']}")
        result.export_status = "DRAFT_EXPORTED_AND_ARCHIVED"

    return result
