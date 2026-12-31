from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pdfplumber
import yaml

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_DIR = ROOT / "bahan pelatihan app"
FIXTURE_DIR = ROOT / "tests" / "fixtures"

BULAN = {
    "JANUARI": 1,
    "FEBRUARI": 2,
    "MARET": 3,
    "APRIL": 4,
    "MEI": 5,
    "JUNI": 6,
    "JULI": 7,
    "AGUSTUS": 8,
    "SEPTEMBER": 9,
    "OKTOBER": 10,
    "NOVEMBER": 11,
    "DESEMBER": 12,
}

GOLDEN = {
    "BKU AGUSTUS 26.pdf": {
        "rows": 36,
        "total_in": 61479200,
        "total_out": 16969500,
        "saldo_akhir": 44509700,
    },
    "BKU SEPTEMBER 26.pdf": {
        "rows": 57,
        "total_in": 49540900,
        "total_out": 13151000,
        "saldo_akhir": 36389900,
    },
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_bku_metadata(path: Path) -> tuple[dict[str, str], int]:
    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)
        text = pdf.pages[0].extract_text() or ""
    metadata: dict[str, str] = {}
    patterns = {
        "periode": r"BULAN\s*:\s*([A-Z]+)\s+TAHUN\s*:\s*(\d{4})",
        "npsn": r"NPSN\s*:\s*(\d+)",
        "sekolah": r"Nama Sekolah\s*:\s*(.+)",
        "sumber_dana": r"Sumber Dana\s*:\s*(.+)",
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, text)
        if not match:
            continue
        if key == "periode":
            metadata["bulan"] = match.group(1)
            metadata["tahun"] = match.group(2)
        else:
            metadata[key] = match.group(1).strip()
    return metadata, page_count


def classify(path: Path) -> dict[str, object]:
    name = path.name
    entry: dict[str, object] = {
        "path": path.relative_to(ROOT).as_posix(),
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }

    if name.startswith("BKU ") and name.endswith(".pdf"):
        metadata, page_count = parse_bku_metadata(path)
        entry.update(
            {
                "kind": "bku_umum_arkas",
                "profile": "BKU_UMUM_ARKAS",
                "page_count": page_count,
            }
        )
        bulan = metadata.get("bulan", "")
        tahun = int(metadata.get("tahun", "0") or 0)
        period = f"{tahun}-{BULAN.get(bulan, 0):02d}" if tahun and bulan else "unknown"
        entry["period"] = period
        fixture_id = f"bku_umum_{period.replace('-', '_')}"
        if name == "BKU BANPEM 26.pdf":
            fixture_id += "_02"
            entry["duplicate_period_group"] = period
        elif name == "BKU NOVEMBER 26.pdf":
            entry["duplicate_period_group"] = period
        entry["fixture_id"] = fixture_id
        if name in GOLDEN:
            entry["role"] = "golden"
            entry["expected"] = GOLDEN[name]
        else:
            entry["role"] = "regression"

        private = dict(entry)
        private["npsn"] = metadata.get("npsn")
        private["sekolah"] = metadata.get("sekolah")
        private["sumber_dana"] = metadata.get("sumber_dana")
        return {"public": entry, "private": private}

    if name.startswith("bku-pajak-") and name.endswith(".pdf"):
        metadata, page_count = parse_bku_metadata(path)
        periode = int(re.search(r"bku-pajak-(\d+)", name).group(1))
        period = f"{metadata.get('tahun', '2026')}-{periode:02d}"
        entry.update(
            {
                "fixture_id": f"bku_pajak_{period.replace('-', '_')}",
                "kind": "bku_pajak_arkas",
                "profile": "BKU_PAJAK_ARKAS",
                "period": period,
                "page_count": page_count,
                "role": "regression",
            }
        )
        private = dict(entry)
        private["npsn"] = metadata.get("npsn")
        private["sekolah"] = metadata.get("sekolah")
        private["sumber_dana"] = metadata.get("sumber_dana")
        return {"public": entry, "private": private}

    if name == "PAJAK JAN-MEI 2026.pdf":
        with pdfplumber.open(path) as pdf:
            page_count = len(pdf.pages)
        entry.update(
            {
                "fixture_id": "pos_tax_receipts_2026_01_05",
                "kind": "pos_tax_receipt_text",
                "profile": "POS_TAX_RECEIPT_TEXT",
                "period": "2026-01..2026-05",
                "page_count": page_count,
                "role": "regression",
            }
        )
        return {"public": entry, "private": dict(entry)}

    if name == "DOKUMEN PBJ LINKED - 2026.xlsx":
        entry.update(
            {
                "fixture_id": "pbj_workbook_2026",
                "kind": "pbj_workbook",
                "profile": "PBJ_XLSX",
                "period": "2026",
                "role": "regression",
            }
        )
        return {"public": entry, "private": dict(entry)}

    raise ValueError(f"Unclassified reference file: {name}")


def main() -> int:
    if not REFERENCE_DIR.is_dir():
        raise SystemExit(f"Reference directory not found: {REFERENCE_DIR}")

    config = yaml.safe_load((ROOT / "config" / "rules_arkas.yaml").read_text(encoding="utf-8"))
    ruleset_version = config["ruleset"]["version"]

    public_entries: list[dict[str, object]] = []
    private_entries: list[dict[str, object]] = []
    for path in sorted(REFERENCE_DIR.iterdir()):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.name not in {
            *GOLDEN.keys(),
            "BKU APRIL 26.pdf",
            "BKU BANPEM 26.pdf",
            "BKU DESEMBER 26.pdf",
            "BKU FEBRUARI  26.pdf",
            "BKU JANAURI 26.pdf",
            "BKU JULI 26.pdf",
            "BKU JUNI 26.pdf",
            "BKU MARET  26.pdf",
            "BKU MEI 26.pdf",
            "BKU NOVEMBER 26.pdf",
            "BKU OKTOBER 26.pdf",
            "bku-pajak-1.pdf",
            "bku-pajak-2.pdf",
            "bku-pajak-3.pdf",
            "bku-pajak-4.pdf",
            "bku-pajak-5.pdf",
            "PAJAK JAN-MEI 2026.pdf",
            "DOKUMEN PBJ LINKED - 2026.xlsx",
        }:
            raise ValueError(f"Unexpected reference file: {path.name}")
        classified = classify(path)
        public_entries.append(classified["public"])
        private_entries.append(classified["private"])

    fixture_ids = [entry["fixture_id"] for entry in public_entries]
    if len(fixture_ids) != len(set(fixture_ids)):
        raise ValueError("Duplicate fixture_id in real manifest")

    public_manifest = {
        "manifest_version": 1,
        "dataset": "local_reference_training",
        "sensitivity": "restricted_local_only",
        "ruleset_version": ruleset_version,
        "note": "Original files and private metadata are not part of the public repository.",
        "fixtures": public_entries,
    }
    private_manifest = dict(public_manifest)
    private_manifest["fixtures"] = private_entries

    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    public_path = FIXTURE_DIR / "real_manifest.json"
    private_path = FIXTURE_DIR / "real_manifest.local.json"
    public_path.write_text(json.dumps(public_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    private_path.write_text(json.dumps(private_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(public_entries)} real fixtures -> {public_path}")
    print(f"wrote private local metadata -> {private_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
