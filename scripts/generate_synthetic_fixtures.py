from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "tests" / "fixtures"
SYNTHETIC_DIR = FIXTURE_DIR / "synthetic"

CANONICAL_KEYS = ["date", "kegiatan", "rekening", "bukti", "uraian", "in", "out", "saldo"]
HEADERS = {
    "date": "TANGGAL",
    "kegiatan": "KODE KEGIATAN",
    "rekening": "KODE REKENING",
    "bukti": "NO. BUKTI",
    "uraian": "URAIAN",
    "in": "PENERIMAAN",
    "out": "PENGELUARAN",
    "saldo": "SALDO",
}
WIDTHS = {
    "date": 62,
    "kegiatan": 55,
    "rekening": 92,
    "bukti": 55,
    "uraian": 250,
    "in": 68,
    "out": 68,
    "saldo": 90,
}
ROW_COUNT_PER_PAGE = 15
ROW_HEIGHT = 22

METADATA = {
    "bulan": "AGUSTUS",
    "tahun": "2026",
    "npsn": "99999999",
    "sekolah": "SD CONTOH NEGERI 1",
    "sumber": "BOSP Reguler Perubahan",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def row(
    date: str = "",
    kegiatan: str = "",
    rekening: str = "",
    bukti: str = "",
    uraian: str = "",
    masuk: str = "0",
    keluar: str = "0",
    saldo: str = "0",
) -> dict[str, str]:
    return {
        "date": date,
        "kegiatan": kegiatan,
        "rekening": rekening,
        "bukti": bukti,
        "uraian": uraian,
        "in": masuk,
        "out": keluar,
        "saldo": saldo,
    }


def _wrap(text: str, font_size: float, max_width: float) -> list[str]:
    lines: list[str] = []
    for raw_line in str(text).split("\n"):
        if not raw_line:
            lines.append("")
            continue
        words = raw_line.split()
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if current and len(candidate) * font_size * 0.5 > max_width:
                lines.append(current)
                current = word
            else:
                current = candidate
        if current:
            lines.append(current)
    return lines or [""]


def _draw_metadata(c: canvas.Canvas, metadata: dict[str, str]) -> float:
    y = 575
    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, y, "B U K U K A S U M U M")
    y -= 14
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, f"BULAN : {metadata['bulan']} TAHUN : {metadata['tahun']}")
    y -= 13
    c.setFont("Helvetica-Bold", 8)
    c.drawString(40, y, "BKU")
    y -= 13
    c.setFont("Helvetica", 8)
    c.drawString(40, y, f"NPSN : {metadata['npsn']}")
    y -= 12
    c.drawString(40, y, f"Nama Sekolah : {metadata['sekolah']}")
    y -= 12
    c.drawString(40, y, f"Sumber Dana : {metadata['sumber']}")
    return y - 14


def _draw_row(
    c: canvas.Canvas,
    y_top: float,
    values: dict[str, str],
    column_keys: list[str],
    *,
    bold: bool = False,
) -> None:
    x = 40.0
    y_bottom = y_top - ROW_HEIGHT
    for key in column_keys:
        width = WIDTHS[key]
        c.rect(x, y_bottom, width, ROW_HEIGHT)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 6.5)
        lines = _wrap(str(values.get(key, "")), 6.5, width - 3)
        line_y = y_top - 8
        for line in lines[:3]:
            c.drawString(x + 2, line_y, line[:60])
            line_y -= 7
        x += width


def draw_bku_pdf(
    path: Path,
    rows: list[dict[str, str]],
    *,
    metadata: dict[str, str] | None = None,
    page2_columns: list[str] | None = None,
    page2_labels: list[str] | None = None,
    column_keys: list[str] | None = None,
    closing_text: str | None = None,
) -> None:
    meta = dict(METADATA)
    if metadata:
        meta.update(metadata)
    columns = list(column_keys or CANONICAL_KEYS)
    pages = [rows[i : i + ROW_COUNT_PER_PAGE] for i in range(0, len(rows), ROW_COUNT_PER_PAGE)] or [[]]
    total_pages = len(pages)

    path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(path), pagesize=landscape(A4), invariant=1)
    c.setTitle(f"BKU {meta['bulan']} {meta['tahun']} sintetis")
    c.setAuthor("SPJBOS synthetic fixture")

    for page_index, page_rows in enumerate(pages, start=1):
        y = _draw_metadata(c, meta)
        page_columns = columns
        if page_index > 1 and page2_columns is not None:
            page_columns = list(page2_columns)
        if page_index == 1:
            labels = [HEADERS[key] for key in page_columns]
        elif page2_labels is not None:
            labels = list(page2_labels)
        else:
            labels = [str(i) for i in range(1, len(page_columns) + 1)]
        header_values = dict(zip(page_columns, labels))

        _draw_row(c, y, header_values, page_columns, bold=True)
        current_y = y - ROW_HEIGHT
        for item in page_rows:
            _draw_row(c, current_y, item, page_columns)
            current_y -= ROW_HEIGHT

        if page_index == total_pages:
            total_in = sum(int(str(item.get("in", "0")).replace(".", "") or 0) for item in rows if str(item.get("in", "")).replace(".", "").isdigit())
            total_out = sum(int(str(item.get("out", "0")).replace(".", "") or 0) for item in rows if str(item.get("out", "")).replace(".", "").isdigit())
            closing_balance = rows[-1]["saldo"] if rows else "0"
            total_row = row(uraian="Jumlah", masuk=f"{total_in:,}".replace(",", "."), keluar=f"{total_out:,}".replace(",", "."), saldo=closing_balance)
            _draw_row(c, current_y, total_row, page_columns)
            if closing_text:
                c.setFont("Helvetica", 7)
                c.drawString(40, current_y - 14, closing_text)
            else:
                c.setFont("Helvetica", 7)
                c.drawString(40, current_y - 14, f"Saldo Buku Kas Umum : Rp. {closing_balance}")

        c.setFont("Helvetica", 7)
        c.drawString(
            40,
            25,
            f"BKU {meta['bulan'].title()} {meta['tahun']} - NPSN : {meta['npsn']}, "
            f"Nama Sekolah : {meta['sekolah']} Halaman {page_index} dari {total_pages}",
        )
        c.showPage()
    c.save()


def generate_valid_single(path: Path) -> list[dict[str, str]]:
    rows = [
        row("01-08-2026", "", "", "", "Saldo Bank Bulan Juli 2026", "0", "0", "0"),
        row("01-08-2026", "", "", "", "Saldo Tunai Bulan Juli 2026", "0", "0", "0"),
        row("06-08-2026", "", "", "BBU02", "Terima Dana BOSP Tahap 2 2026", "1.000.000", "0", "1.000.000"),
        row("07-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU001", "Kertas Hvs A4", "0", "250.000", "750.000"),
        row("31-08-2026", "", "", "", "Bunga Bank", "0", "0", "750.000"),
        row("31-08-2026", "", "", "", "Pajak Bunga", "0", "0", "750.000"),
    ]
    draw_bku_pdf(path, rows, closing_text="Saldo Buku Kas Umum : Rp. 750.000")
    return rows


def _multipage_rows() -> tuple[list[dict[str, str]], int]:
    rows = [
        row("01-08-2026", "", "", "", "Saldo Bank Bulan Juli 2026", "0", "0", "0"),
        row("01-08-2026", "", "", "", "Saldo Tunai Bulan Juli 2026", "0", "0", "0"),
        row("02-08-2026", "", "", "BBU01", "Terima Dana BOSP Tahap 1 2026", "2.000.000", "0", "2.000.000"),
    ]
    saldo = 2_000_000
    for index in range(1, 18):
        saldo -= 10_000
        rows.append(
            row(
                f"{index:02d}-08-2026",
                "02.06.01.",
                "5.1.02.01.01.00\n25",
                f"BPU{index:03d}",
                f"Belanja sintetis ke-{index}",
                "0",
                "10.000",
                f"{saldo:,}".replace(",", "."),
            )
        )
    rows.append(row("31-08-2026", "", "", "", "Bunga Bank", "0", "0", f"{saldo:,}".replace(",", ".")))
    return rows, saldo


def generate_multipage(path: Path) -> list[dict[str, str]]:
    rows, saldo = _multipage_rows()
    draw_bku_pdf(path, rows, closing_text=f"Saldo Buku Kas Umum : Rp. {saldo:,}".replace(",", "."))
    return rows


def generate_opening_positive(path: Path) -> list[dict[str, str]]:
    rows = [
        row("01-08-2026", "", "", "", "Saldo Bank Bulan Juli 2026", "0", "0", "150.000"),
        row("07-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU001", "Kertas Hvs A4", "0", "50.000", "100.000"),
    ]
    draw_bku_pdf(path, rows, closing_text="Saldo Buku Kas Umum : Rp. 100.000")
    return rows


def generate_anomaly(path: Path) -> list[dict[str, str]]:
    rows = [
        row("01-08-2026", "", "", "", "Saldo Bank Bulan Juli 2026", "0", "0", "0"),
        row("06-08-2026", "", "", "BPU001", "Penerimaan ganda satu", "500.000", "0", "500.000"),
        row("06-08-2026", "", "", "BPU001", "Penerimaan ganda dua", "500.000", "0", "1.000.000"),
        row("07-08-2026", "02.06.01.", "", "BPU003", "Kode rekening kosong", "0", "100.000", "900.000"),
        row("08-08-2026", "02.06.01.", "9.9.9.9.9.9", "BPU004", "Kode rekening tidak dikenal", "0", "100.000", "800.000"),
        row("30-09-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU005", "Tanggal luar periode", "0", "100.000", "700.000"),
        row("09-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU006", "Penerimaan dan pengeluaran satu baris", "50.000", "25.000", "725.000"),
        row("10-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU008", "=SUM(A1:A2) formula string", "0", "25.000", "700.000"),
    ]
    draw_bku_pdf(path, rows, closing_text="Saldo Buku Kas Umum : Rp. 700.000")
    return rows


def generate_edge_rows(path: Path) -> list[dict[str, str]]:
    rows = [
        row("01-08-2026", "", "", "", "Saldo Bank Bulan Juli 2026", "0", "0", "100.000"),
        row("01-08-2026", "", "", "", "Saldo Tunai Bulan Juli 2026", "0", "0", "50.000"),
        row("02-08-2026", "", "", "", "Tarik Tunai Bank", "0", "0", "150.000"),
        row("02-08-2026", "", "", "", "Setor Tunai ke Bank", "0", "0", "150.000"),
        row("03-08-2026", "", "", "", "Penerimaan tanpa nomor bukti", "25.000", "0", "175.000"),
        row("04-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "", "Belanja tanpa nomor bukti", "0", "10.000", "165.000"),
        row("05-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU001", "Koreksi tanda kurung", "(5.000)", "0", "160.000"),
        row("05-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU002", "Koreksi minus belakang", "0", "5.000-", "165.000"),
        row("06-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU003", "Belanja dengan uraian", "0", "10.000", "155.000"),
        row("", "", "", "", "lanjutan uraian baris sebelumnya", "", "", ""),
        row("07-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU004", "Baris nol informatif", "0", "0", "155.000"),
    ]
    draw_bku_pdf(path, rows, closing_text="Saldo Buku Kas Umum : Rp. 155.000")
    return rows


def generate_tax_cross_period(path: Path) -> list[dict[str, str]]:
    rows = [
        row("01-08-2026", "", "", "", "Saldo Bank Bulan Juli 2026", "0", "0", "1.000.000"),
        row("25-08-2026", "02.06.01.", "5.1.02.01.01.00\n25", "BPU001", "Belanja kena PPN", "0", "111.000", "889.000"),
        row("25-08-2026", "", "", "", "Pajak PPN masukan", "0", "11.000", "878.000"),
        row("31-08-2026", "", "", "", "PPh 21 disetor bulan depan", "0", "21.000", "857.000"),
        row("02-09-2026", "", "", "", "Setoran pajak periode Agustus", "0", "32.000", "825.000"),
    ]
    draw_bku_pdf(path, rows, closing_text="Saldo Buku Kas Umum : Rp. 825.000")
    return rows


def generate_columns_7(path: Path) -> list[dict[str, str]]:
    columns = ["date", "rekening", "bukti", "uraian", "in", "out", "saldo"]
    rows = [
        row("06-08-2026", "", "BBU02", "Terima Dana BOSP", "1.000.000", "0", "1.000.000"),
        row("07-08-2026", "5.1.02.01.01.00\n25", "BPU001", "Kertas Hvs A4", "0", "250.000", "750.000"),
    ]
    draw_bku_pdf(path, rows, column_keys=columns, closing_text="Saldo Buku Kas Umum : Rp. 750.000")
    return rows


def generate_header_reordered(path: Path) -> list[dict[str, str]]:
    rows, saldo = _multipage_rows()
    reordered = ["date", "kegiatan", "rekening", "bukti", "uraian", "saldo", "in", "out"]
    draw_bku_pdf(
        path,
        rows,
        page2_columns=reordered,
        page2_labels=[HEADERS[key] for key in reordered],
        closing_text=f"Saldo Buku Kas Umum : Rp. {saldo:,}".replace(",", "."),
    )
    return rows


def generate_scan_only(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=landscape(A4), invariant=1)
    c.rect(40, 40, 760, 500)
    c.showPage()
    c.save()


def generate_broken_table(path: Path) -> None:
    meta = dict(METADATA)
    c = canvas.Canvas(str(path), pagesize=landscape(A4), invariant=1)
    y = _draw_metadata(c, meta)
    c.setFont("Helvetica", 7)
    for line in (
        "TANGGAL KODE KEGIATAN KODE REKENING NO. BUKTI URAIAN PENERIMAAN PENGELUARAN SALDO",
        "06-08-2026 BBU02 Terima Dana BOSP 1.000.000 0 1.000.000",
        "07-08-2026 BPU001 Kertas Hvs A4 0 250.000 750.000",
    ):
        c.drawString(40, y, line)
        y -= 10
    c.showPage()
    c.save()


def generate_legacy_sqlite(path: Path) -> None:
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            """
            CREATE TABLE documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sha256_pdf TEXT NOT NULL,
                rules_hash TEXT NOT NULL,
                nama_file TEXT NOT NULL,
                status_validasi TEXT NOT NULL,
                error_count INTEGER NOT NULL DEFAULT 0,
                warning_count INTEGER NOT NULL DEFAULT 0,
                saldo_akhir INTEGER NOT NULL DEFAULT 0,
                metadata_json TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                processed_at TEXT NOT NULL,
                UNIQUE (sha256_pdf, rules_hash)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO documents (
                sha256_pdf, rules_hash, nama_file, status_validasi,
                error_count, warning_count, saldo_akhir,
                metadata_json, summary_json, processed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "0" * 64,
                "legacy-rules-hash",
                "legacy.pdf",
                "PASS",
                0,
                0,
                750000,
                "{}",
                "{}",
                "2026-08-31T00:00:00+00:00",
            ),
        )
        conn.commit()
    finally:
        conn.close()


def add_manifest_entry(
    entries: list[dict[str, object]],
    path: Path,
    kind: str,
    purpose: str,
    expected: str,
    expected_rows: int | None = None,
) -> None:
    data = path.read_bytes()
    entry: dict[str, object] = {
        "path": path.relative_to(FIXTURE_DIR).as_posix(),
        "kind": kind,
        "purpose": purpose,
        "expected": expected,
        "size_bytes": len(data),
        "sha256": sha256_bytes(data),
    }
    if expected_rows is not None:
        entry["expected_rows"] = expected_rows
    entries.append(entry)


def main() -> int:
    SYNTHETIC_DIR.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, object]] = []

    valid_path = SYNTHETIC_DIR / "synthetic_valid_single.pdf"
    valid_rows = generate_valid_single(valid_path)
    add_manifest_entry(entries, valid_path, "synthetic_bku", "BKU valid satu halaman", "parse_ok", len(valid_rows))

    multipage_path = SYNTHETIC_DIR / "synthetic_multipage.pdf"
    multipage_rows = generate_multipage(multipage_path)
    add_manifest_entry(
        entries,
        multipage_path,
        "synthetic_bku",
        "Multi-halaman, repeated numeric header, multiline kode rekening",
        "parse_ok",
        len(multipage_rows),
    )

    opening_path = SYNTHETIC_DIR / "synthetic_opening_positive.pdf"
    opening_rows = generate_opening_positive(opening_path)
    add_manifest_entry(entries, opening_path, "synthetic_bku", "Saldo awal lebih dari nol", "parse_ok", len(opening_rows))

    anomaly_path = SYNTHETIC_DIR / "synthetic_anomaly.pdf"
    anomaly_rows = generate_anomaly(anomaly_path)
    add_manifest_entry(
        entries,
        anomaly_path,
        "synthetic_bku",
        "Duplikat bukti, gap, kode kosong/tidak dikenal, tanggal luar periode, row-side, formula string",
        "validation_anomaly",
        len(anomaly_rows),
    )

    edge_path = SYNTHETIC_DIR / "synthetic_edge_rows.pdf"
    edge_rows = generate_edge_rows(edge_path)
    add_manifest_entry(
        entries,
        edge_path,
        "synthetic_bku",
        "Baris lanjutan, mutasi kas/bank, tanpa nomor bukti, nominal negatif/tanda kurung, nol informatif",
        "parse_ok",
        len(edge_rows),
    )

    tax_path = SYNTHETIC_DIR / "synthetic_tax_cross_period.pdf"
    tax_rows = generate_tax_cross_period(tax_path)
    add_manifest_entry(
        entries,
        tax_path,
        "synthetic_bku",
        "Pajak lintas tanggal, jenis, dan bulan",
        "parse_ok",
        len(tax_rows),
    )

    columns_path = SYNTHETIC_DIR / "synthetic_columns_7.pdf"
    columns_rows = generate_columns_7(columns_path)
    add_manifest_entry(entries, columns_path, "synthetic_bku", "Tabel 7 kolom", "column_variant", len(columns_rows))

    reordered_path = SYNTHETIC_DIR / "synthetic_header_reordered.pdf"
    reordered_rows = generate_header_reordered(reordered_path)
    add_manifest_entry(
        entries,
        reordered_path,
        "synthetic_bku",
        "Header halaman kedua berubah urutan",
        "parse_ok",
        len(reordered_rows),
    )

    not_pdf = SYNTHETIC_DIR / "malformed_not_pdf.pdf"
    not_pdf.write_bytes(b"bukan pdf\n")
    add_manifest_entry(entries, not_pdf, "malformed", "Non-PDF", "reject")

    empty_pdf = SYNTHETIC_DIR / "malformed_empty.pdf"
    empty_pdf.write_bytes(b"")
    add_manifest_entry(entries, empty_pdf, "malformed", "File kosong", "reject")

    truncated_pdf = SYNTHETIC_DIR / "malformed_truncated.pdf"
    valid_bytes = valid_path.read_bytes()
    truncated_pdf.write_bytes(valid_bytes[: max(1, len(valid_bytes) // 3)])
    add_manifest_entry(entries, truncated_pdf, "malformed", "PDF terpotong", "reject")

    scan_pdf = SYNTHETIC_DIR / "malformed_scan_only.pdf"
    generate_scan_only(scan_pdf)
    add_manifest_entry(entries, scan_pdf, "malformed", "PDF tanpa text layer", "reject")

    corrupt_pdf = SYNTHETIC_DIR / "malformed_corrupt.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\nnot a real pdf\n%%EOF\n")
    add_manifest_entry(entries, corrupt_pdf, "malformed", "Header PDF valid tetapi struktur rusak", "reject")

    broken_table_pdf = SYNTHETIC_DIR / "malformed_broken_table.pdf"
    generate_broken_table(broken_table_pdf)
    add_manifest_entry(
        entries,
        broken_table_pdf,
        "malformed",
        "Teks tabel tanpa garis/struktur tabel",
        "parse_warn_or_reject",
    )

    legacy_db = SYNTHETIC_DIR / "legacy_documents.sqlite"
    generate_legacy_sqlite(legacy_db)
    add_manifest_entry(entries, legacy_db, "legacy_db", "SQLite dokumen legacy", "migration_fixture")

    manifest = {
        "generator": "scripts/generate_synthetic_fixtures.py",
        "fixtures": entries,
    }
    manifest_path = FIXTURE_DIR / "synthetic_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"generated {len(entries)} synthetic fixtures -> {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
