from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from pathlib import Path
from typing import Any

from src.application.errors import ParserError
from src.pipeline import process_pdf


def _json_default(value: Any) -> Any:
    if hasattr(value, "value"):
        return value.value
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _print_human(result: Any) -> None:
    validation = result.validation_result
    status = validation.status.value if validation else "UNKNOWN"
    print(f"status={status}")
    print(f"source_sha256={result.source_sha256}")
    print(f"rules_hash={result.rules_hash}")
    if result.document_id is not None:
        print(f"document_id={result.document_id}")
    print(f"export_status={result.export_status}")
    print(f"total_penerimaan={result.summary.get('total_penerimaan')}")
    print(f"total_pengeluaran={result.summary.get('total_pengeluaran')}")
    print(f"saldo_akhir={result.summary.get('saldo_akhir')}")
    print(f"findings_error={result.summary.get('finding_counts', {}).get('ERROR', 0)}")
    print(f"findings_warning={result.summary.get('finding_counts', {}).get('WARNING', 0)}")
    for path in result.output_refs:
        if not path.startswith("manifest_sha256:"):
            print(f"output={path}")
    if validation and validation.status.value == "FAIL":
        print("final_gate=BLOCKED_FAIL")
    elif validation and validation.status.value == "WARN":
        print("final_gate=HELD_WARN_POLICY_TBD")
    else:
        print("final_gate=PASS_TO_REVIEW")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spjbos",
        description="Proses PDF BKU Umum menjadi hasil normalisasi, validasi, registry, dan ekspor draf.",
    )
    parser.add_argument("pdf", help="Path file PDF BKU Umum")
    parser.add_argument(
        "--db",
        default=os.getenv("SPJBOS_DB_PATH", "data/spjbos.sqlite"),
        help="Path SQLite registry dokumen",
    )
    parser.add_argument(
        "--export-dir",
        default=os.getenv("SPJBOS_EXPORT_DIR", "exports"),
        help="Direktori output workbook draf",
    )
    parser.add_argument(
        "--archive-dir",
        default=os.getenv("SPJBOS_ARCHIVE_DIR"),
        help="Jika diisi, buat bundle arsip draf di direktori ini",
    )
    parser.add_argument("--no-db", action="store_true", help="Jangan simpan registry SQLite")
    parser.add_argument("--no-export", action="store_true", help="Jangan buat workbook ekspor")
    parser.add_argument("--previous-period", help="Periode sebelumnya, format YYYY-MM")
    parser.add_argument("--previous-closing", type=int, help="Saldo akhir periode sebelumnya")
    parser.add_argument("--actor", help="Aktor proses untuk metadata arsip")
    parser.add_argument("--json", action="store_true", help="Cetak hasil lengkap sebagai JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    previous_period = None
    if args.previous_period and args.previous_closing is not None:
        previous_period = {
            "period": args.previous_period,
            "saldo_akhir": args.previous_closing,
        }

    try:
        result = process_pdf(
            args.pdf,
            db_path=None if args.no_db else args.db,
            export_dir=None if args.no_export else args.export_dir,
            archive_dir=args.archive_dir,
            previous_period=previous_period,
            actor=args.actor,
        )
    except ParserError as exc:
        print(f"ERROR [{exc.code}] {exc.message}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR [PIPELINE] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json:
        payload = dataclasses.asdict(result)
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default))
    else:
        _print_human(result)

    if result.validation_result and result.validation_result.status.value == "FAIL":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
