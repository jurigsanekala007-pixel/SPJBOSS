from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from src.application.errors import ParserError
from src.archive import (
    ArchiveFile,
    ArchiveGateError,
    create_archive_bundle,
    verify_archive_bundle,
)
from src.config_loader import load_config, rules_hash
from src.contracts import Finding, RunResult
from src.exporters import ExportGateError, export_workbook, load_workbook_contract
from src.normalizer_bku import normalize_bku
from src.parser_pdf import parse_pdf
from src.pipeline import process_pdf
from src.sanitizers import parse_amount
from src.schemas import FindingStage, Severity, ValidationStatus
from src.storage_sqlite import list_documents
from src.validator import validate_bku

ROOT = Path(__file__).resolve().parent
FIXTURE_DIR = ROOT / "tests" / "fixtures"
SYNTHETIC_DIR = FIXTURE_DIR / "synthetic"

EXPECTED_SYNTHETIC_STATUS = {
    "synthetic_valid_single.pdf": ValidationStatus.PASS.value,
    "synthetic_opening_positive.pdf": ValidationStatus.PASS.value,
    "synthetic_multipage.pdf": ValidationStatus.PASS.value,
    "synthetic_header_reordered.pdf": ValidationStatus.PASS.value,
    "synthetic_edge_rows.pdf": ValidationStatus.FAIL.value,
    "synthetic_anomaly.pdf": ValidationStatus.WARN.value,
    "synthetic_tax_cross_period.pdf": ValidationStatus.WARN.value,
    "synthetic_columns_7.pdf": ValidationStatus.FAIL.value,
    "malformed_broken_table.pdf": ValidationStatus.WARN.value,
}

WORKBOOK_SHEETS = [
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

OVERLAP_METRICS = (
    "total_penerimaan",
    "total_pengeluaran",
    "saldo_akhir",
    "belanja_bpu_murni",
)


class VerifyReport:
    def __init__(self) -> None:
        self.checks = 0
        self.failures: list[str] = []
        self.blocked: list[str] = []

    def ok(self, message: str) -> None:
        self.checks += 1
        print(f"[OK] {message}")

    def fail(self, message: str) -> None:
        self.checks += 1
        self.failures.append(message)
        print(f"[FAIL] {message}")

    def blocked(self, message: str) -> None:
        self.blocked.append(message)
        print(f"[BLOCKED] {message}")

    def check(self, condition: bool, ok_message: str, fail_message: str) -> None:
        if condition:
            self.ok(ok_message)
        else:
            self.fail(fail_message)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def manifest_entry_path(manifest_name: str, relative_path: str) -> Path:
    if manifest_name == "synthetic_manifest.json":
        return FIXTURE_DIR / relative_path
    return ROOT / relative_path


def verify_scaffold(report: VerifyReport) -> dict[str, Any]:
    config = load_config()
    rules_hash_value = rules_hash(config)
    report.check(
        config["ruleset"]["name"] == "ARKAS_BKU",
        "ruleset ARKAS_BKU termuat",
        "ruleset name tidak sesuai",
    )
    report.check(
        len(rules_hash_value) == 64,
        "rules_hash deterministik 64 karakter",
        "rules_hash tidak valid",
    )
    report.check(
        ValidationStatus.PASS.value == "PASS"
        and Severity.WARNING.value == "WARNING"
        and FindingStage.PARSER.value == "PARSER",
        "enum kontrak dasar valid",
        "enum kontrak dasar rusak",
    )
    report.check(parse_amount("1.234.567") == 1_234_567, "sanitizer amount valid", "sanitizer amount salah")
    report.check(bool(Finding and RunResult), "kontrak Finding/RunResult tersedia", "kontrak hilang")
    return config


def verify_manifest_hashes(report: VerifyReport) -> None:
    for manifest_name in ("synthetic_manifest.json", "real_manifest.json"):
        manifest_path = FIXTURE_DIR / manifest_name
        if not manifest_path.is_file():
            report.fail(f"Manifest tidak ditemukan: {manifest_name}")
            continue
        manifest = load_json(manifest_path)
        for entry in manifest.get("fixtures", []):
            relative_path = entry.get("path")
            expected_hash = entry.get("sha256")
            if not relative_path or not expected_hash:
                continue
            path = manifest_entry_path(manifest_name, relative_path)
            if not path.is_file():
                if manifest_name == "real_manifest.json":
                    report.blocked(f"Fixture lokal tidak tersedia: {relative_path}")
                else:
                    report.fail(f"Fixture sintetis hilang: {relative_path}")
                continue
            actual_hash = sha256_file(path)
            report.check(
                actual_hash == expected_hash,
                f"hash cocok: {relative_path}",
                f"hash berubah: {relative_path}",
            )


def verify_synthetic_fixtures(report: VerifyReport, config: dict[str, Any], temp_root: Path) -> None:
    manifest = load_json(FIXTURE_DIR / "synthetic_manifest.json")
    accepted_results: dict[str, tuple[Any, Any, Any]] = {}

    for entry in manifest.get("fixtures", []):
        relative_path = entry.get("path", "")
        if not relative_path.lower().endswith(".pdf"):
            continue
        path = FIXTURE_DIR / relative_path
        name = path.name
        if not path.is_file():
            report.fail(f"PDF sintetis hilang: {relative_path}")
            continue

        if entry.get("expected") == "reject":
            try:
                parse_pdf(path, config=config)
            except ParserError:
                report.ok(f"PDF ditolak sesuai ekspektasi: {name}")
            except Exception as exc:  # noqa: BLE001 - verifikasi baseline mencatat semua kegagalan
                report.fail(f"PDF reject menghasilkan exception salah {name}: {type(exc).__name__}: {exc}")
            else:
                report.fail(f"PDF seharusnya ditolak tetapi berhasil diparse: {name}")
            continue

        try:
            parsed = parse_pdf(path, config=config)
            normalized = normalize_bku(parsed, config)
            validation = validate_bku(parsed, normalized, config)
        except Exception as exc:  # noqa: BLE001
            report.fail(f"Fixture sintetis gagal diproses {name}: {type(exc).__name__}: {exc}")
            continue

        accepted_results[name] = (parsed, normalized, validation)
        expected_status = EXPECTED_SYNTHETIC_STATUS.get(name)
        if expected_status:
            report.check(
                validation.status.value == expected_status,
                f"status {name} = {expected_status}",
                f"status {name} = {validation.status.value}, diharapkan {expected_status}",
            )
        else:
            report.fail(f"Status ekspektasi baseline belum dicatat: {name}")

        if "expected_rows" in entry:
            report.check(
                len(parsed.raw_rows) == entry["expected_rows"],
                f"jumlah baris {name} = {entry['expected_rows']}",
                f"jumlah baris {name} = {len(parsed.raw_rows)}, diharapkan {entry['expected_rows']}",
            )

        report.check(
            len(normalized.detail_rows) == len(parsed.raw_rows) == len(normalized.row_links),
            f"row accounting {name} konsisten",
            f"row accounting {name} tidak konsisten",
        )
        report.check(
            all(row["source_ref"]["source_sha256"] == parsed.source_sha256 for row in normalized.detail_rows),
            f"source traceability {name}",
            f"source traceability {name} rusak",
        )
        report.check(
            validation.reconciliation_summary["internal_difference_in_rp"] == 0
            and validation.reconciliation_summary["internal_difference_out_rp"] == 0,
            f"partisi komponen rekonsiliasi {name} seimbang",
            f"partisi komponen rekonsiliasi {name} tidak seimbang",
        )
        for metric in OVERLAP_METRICS:
            report.check(
                validation.summary[metric] == validation.reconciliation_summary[metric],
                f"overlap metric konsisten {metric} pada {name}",
                f"overlap metric berbeda {metric} pada {name}",
            )
        if validation.summary["koreksi_masuk"] < 0:
            report.ok(
                f"relasi subset penerimaan tidak dipaksa pada {name}: ada koreksi masuk negatif/kontra"
            )
        else:
            report.check(
                validation.summary["penerimaan_murni"]
                <= validation.summary["penerimaan_transaksi"],
                f"relasi penerimaan murni <= transaksi pada {name}",
                f"relasi penerimaan salah pada {name}",
            )

    valid_path = SYNTHETIC_DIR / "synthetic_valid_single.pdf"
    valid_result = process_pdf(
        valid_path,
        config,
        db_path=temp_root / "synthetic-registry.sqlite",
        export_dir=temp_root / "synthetic-exports",
        archive_dir=temp_root / "synthetic-archives",
    )
    report.check(
        valid_result.validation_result.status == ValidationStatus.PASS,
        "pipeline sintetis valid PASS",
        "pipeline sintetis valid tidak PASS",
    )
    workbook_path = Path(valid_result.output_refs[0])
    archive_path = Path(valid_result.output_refs[1])
    workbook = load_workbook_contract(workbook_path)
    report.check(
        workbook.sheetnames == WORKBOOK_SHEETS,
        "workbook sintetis memiliki 9 sheet kontrak",
        f"sheet workbook sintetis tidak sesuai: {workbook.sheetnames}",
    )
    verified_archive = verify_archive_bundle(archive_path)
    report.check(
        verified_archive["file_count"] >= 3,
        "arsip sintetis terverifikasi dan berisi source/output/metadata",
        "arsip sintetis tidak lengkap",
    )

    repeat_valid = process_pdf(
        valid_path,
        config,
        db_path=temp_root / "synthetic-registry.sqlite",
        export_dir=temp_root / "synthetic-exports-repeat",
    )
    synthetic_documents = list_documents(temp_root / "synthetic-registry.sqlite")
    report.check(
        repeat_valid.document_id == valid_result.document_id and len(synthetic_documents) == 1,
        "registry sintetis idempoten",
        "registry sintetis menggandakan dokumen",
    )

    for name in ("synthetic_anomaly.pdf", "synthetic_columns_7.pdf"):
        path = SYNTHETIC_DIR / name
        gated = process_pdf(
            path,
            config,
            db_path=None,
            export_dir=temp_root / f"gate-{name}",
        )
        try:
            export_workbook(
                gated,
                temp_root / f"final-{name}.xlsx",
                final=True,
                verified=True,
            )
        except ExportGateError:
            report.ok(f"export final ditahan: {name}")
        else:
            report.fail(f"export final seharusnya ditolak: {name}")

        if gated.validation_result.status == ValidationStatus.FAIL:
            try:
                create_archive_bundle(
                    temp_root / f"final-{name}.zip",
                    [ArchiveFile(path, f"source/{path.name}", "SOURCE")],
                    validation_status=gated.validation_result.status.value,
                    final=True,
                    verified=True,
                )
            except ArchiveGateError:
                report.ok(f"arsip final FAIL ditahan: {name}")
            else:
                report.fail(f"arsip final FAIL seharusnya ditolak: {name}")


def verify_golden_fixtures(report: VerifyReport, config: dict[str, Any], temp_root: Path) -> None:
    manifest = load_json(FIXTURE_DIR / "real_manifest.json")
    golden_entries = [entry for entry in manifest.get("fixtures", []) if entry.get("role") == "golden"]
    if not golden_entries:
        report.blocked("Tidak ada entri golden pada real_manifest.json")
        return

    missing = [entry["path"] for entry in golden_entries if not (ROOT / entry["path"]).is_file()]
    if missing:
        for path in missing:
            report.blocked(f"Golden lokal tidak tersedia; dilewati di lingkungan ini: {path}")
        return

    db_path = temp_root / "golden-registry.sqlite"
    export_dir = temp_root / "golden-exports"
    archive_dir = temp_root / "golden-archives"
    previous_period: dict[str, Any] | None = None
    first_result = None
    first_entry = None

    for entry in sorted(golden_entries, key=lambda item: item.get("period", "")):
        path = ROOT / entry["path"]
        expected = entry["expected"]
        result = process_pdf(
            path,
            config,
            db_path=db_path,
            export_dir=export_dir,
            archive_dir=archive_dir,
            previous_period=previous_period,
        )
        summary = result.summary
        validation = result.validation_result
        report.check(
            result.source_sha256 == sha256_file(path) == entry["sha256"],
            f"hash golden cocok: {entry['fixture_id']}",
            f"hash golden tidak cocok: {entry['fixture_id']}",
        )
        report.check(
            validation.status == ValidationStatus.PASS,
            f"golden PASS: {entry['fixture_id']}",
            f"golden tidak PASS: {entry['fixture_id']} / {validation.status.value}",
        )
        report.check(
            len(result.normalized_data.detail_rows) == expected["rows"],
            f"baris golden {entry['fixture_id']} = {expected['rows']}",
            f"baris golden {entry['fixture_id']} = {len(result.normalized_data.detail_rows)}",
        )
        report.check(
            summary["total_penerimaan"] == expected["total_in"],
            f"total masuk golden {entry['fixture_id']} = {expected['total_in']}",
            f"total masuk golden {entry['fixture_id']} = {summary['total_penerimaan']}",
        )
        report.check(
            summary["total_pengeluaran"] == expected["total_out"],
            f"total keluar golden {entry['fixture_id']} = {expected['total_out']}",
            f"total keluar golden {entry['fixture_id']} = {summary['total_pengeluaran']}",
        )
        report.check(
            summary["saldo_akhir"] == expected["saldo_akhir"],
            f"saldo akhir golden {entry['fixture_id']} = {expected['saldo_akhir']}",
            f"saldo akhir golden {entry['fixture_id']} = {summary['saldo_akhir']}",
        )
        report.check(
            summary["checks"]["cash_subledger"]["status"] == "PASS"
            and summary["checks"]["cash_subledger"]["difference_rp"] == 0,
            f"sub-ledger kas/bank golden seimbang: {entry['fixture_id']}",
            f"sub-ledger kas/bank golden tidak seimbang: {entry['fixture_id']}",
        )
        report.check(
            summary["checks"]["previous_period_chain"]["status"] in {"PASS", "NOT_AVAILABLE"},
            f"chain golden valid: {entry['fixture_id']}",
            f"chain golden bermasalah: {entry['fixture_id']}",
        )

        workbook_ref = next(ref for ref in result.output_refs if ref.endswith(".xlsx"))
        archive_ref = next(ref for ref in result.output_refs if ref.endswith(".zip"))
        workbook = load_workbook_contract(workbook_ref)
        report.check(
            workbook.sheetnames == WORKBOOK_SHEETS,
            f"workbook golden lengkap: {entry['fixture_id']}",
            f"workbook golden tidak lengkap: {entry['fixture_id']}",
        )
        archive_verification = verify_archive_bundle(archive_ref)
        report.check(
            archive_verification["manifest"]["validation_status"] == "PASS",
            f"arsip golden terverifikasi: {entry['fixture_id']}",
            f"arsip golden gagal verifikasi: {entry['fixture_id']}",
        )

        if first_result is None:
            first_result = result
            first_entry = entry
        previous_period = {
            "period": entry["period"],
            "saldo_akhir": summary["saldo_akhir"],
            "npsn": result.metadata.get("npsn"),
            "sumber_dana": result.metadata.get("sumber_dana"),
            "tahun": result.metadata.get("tahun"),
        }

    if first_result is not None and first_entry is not None:
        repeated = process_pdf(
            ROOT / first_entry["path"],
            config,
            db_path=db_path,
            export_dir=export_dir,
        )
        documents = list_documents(db_path)
        report.check(
            repeated.document_id == first_result.document_id and len(documents) == len(golden_entries),
            "registry golden idempoten tanpa duplikasi",
            f"registry golden bermasalah: ids={[doc['id'] for doc in documents]}",
        )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    report = VerifyReport()
    config = verify_scaffold(report)
    verify_manifest_hashes(report)

    temp_root = Path(tempfile.mkdtemp(prefix="spjbos-verify-"))
    try:
        verify_synthetic_fixtures(report, config, temp_root)
        verify_golden_fixtures(report, config, temp_root)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    print("\n=== RINGKASAN VERIFIKASI LOKAL B7 ===")
    print(f"checks={report.checks}")
    print(f"blocked={len(report.blocked)}")
    for item in report.blocked:
        print(f"  - {item}")
    if report.failures:
        print(f"failures={len(report.failures)}")
        for failure in report.failures:
            print(f"  - {failure}")
        print("verify_local: FAILED")
        return 1

    print("verify_local: B7 baseline checks OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
