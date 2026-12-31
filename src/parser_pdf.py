from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pdfplumber

from src.application.errors import ParserError
from src.config_loader import load_config, rules_hash as compute_rules_hash
from src.contracts import Finding, ParseResult
from src.sanitizers import parse_amount, parse_date, sha256_file
from src.schemas import FindingStage, Severity

PARSER_VERSION = "0.1.0-baseline"
DEFAULT_PROFILE = "BKU_UMUM_ARKAS"

HEADER_ALIASES = {
    "TANGGAL": "date",
    "KODE KEGIATAN": "kegiatan",
    "KODE REKENING": "rekening",
    "NO BUKTI": "bukti",
    "NOMOR BUKTI": "bukti",
    "URAIAN": "uraian",
    "PENERIMAAN": "amount_in_rp",
    "PENERIMAAN / DEBIT": "amount_in_rp",
    "PENGELUARAN": "amount_out_rp",
    "PENGELUARAN / KREDIT": "amount_out_rp",
    "SALDO": "saldo_rp",
}
ALL_FIELDS = tuple(dict.fromkeys(HEADER_ALIASES.values()))
OPTIONAL_FIELDS = {"kegiatan", "rekening", "bukti"}
CORE_FIELDS = tuple(field for field in ALL_FIELDS if field not in OPTIONAL_FIELDS)
DATE_LINE_RE = re.compile(r"^(\d{2}-\d{2}-\d{4})\s+(.*)$")
DATE_TOKEN_RE = re.compile(r"^\d{2}-\d{2}-\d{4}$")
MONTHS = {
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
CLOSING_KEYS = (
    "saldo buku kas umum",
    "pada hari ini",
    "menyetujui",
    "kepala sekolah",
    "bendahara",
    "nip.",
)
TOTAL_FIELDS = {
    "amount_in_rp": "total_in",
    "amount_out_rp": "total_out",
    "saldo_rp": "saldo_akhir",
}


def _ws(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _normalize_header(value: Any) -> str:
    return _ws(value).upper().replace(".", "")


def _map_header(cells: list[Any]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(cells):
        field = HEADER_ALIASES.get(_normalize_header(cell))
        if field and field not in mapping:
            mapping[field] = index
    if len(mapping) < 2:
        return None
    return mapping


def _looks_like_header(cells: list[Any]) -> bool:
    normalized = [_normalize_header(cell) for cell in cells]
    return any(label in HEADER_ALIASES for label in normalized if label)


def _is_numeric_header(cells: list[Any]) -> bool:
    values = [_ws(cell) for cell in cells]
    if len(values) < 2 or any(not value for value in values):
        return False
    return values == [str(index) for index in range(1, len(values) + 1)]


def _normalize_rekening(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"[0-9.\s]+", text):
        return re.sub(r"\s+", "", text)
    return _ws(text)


def _clean_value(value: Any) -> str | None:
    text = _ws(value)
    return text or None


def _raw_cells(row: list[Any]) -> list[str]:
    return [str(cell) if cell is not None else "" for cell in row]


def _raw_text(cells: list[str]) -> str:
    return " | ".join(_ws(cell) for cell in cells if _ws(cell))


def _source_ref(
    source_sha256: str,
    page_number: int,
    table_number: int | None = None,
    row_number: int | None = None,
    row_index: int | None = None,
) -> dict[str, Any]:
    ref: dict[str, Any] = {
        "source_sha256": source_sha256,
        "page_number": page_number,
    }
    if table_number is not None:
        ref["table_number"] = table_number
    if row_number is not None:
        ref["row_number"] = row_number
    if row_index is not None:
        ref["row_index"] = row_index
    return ref


def _warning(
    code: str,
    message: str,
    source_ref: dict[str, Any],
    rules_hash: str,
    *,
    severity: Severity = Severity.WARNING,
    observed_value: Any = None,
    expected_value: Any = None,
) -> Finding:
    return Finding(
        code=code,
        severity=severity,
        message=message,
        stage=FindingStage.PARSER,
        source_ref=source_ref,
        observed_value=observed_value,
        expected_value=expected_value,
        rules_hash=rules_hash,
    )


def _extract_metadata(
    page_texts: list[str],
    source_sha256: str,
    rules_hash: str,
    warnings: list[Finding],
) -> dict[str, Any]:
    text = "\n".join(page_texts)
    first_page = page_texts[0] if page_texts else ""

    month_match = re.search(r"BULAN\s*:\s*([A-Za-z]+)\s+TAHUN\s*:\s*(\d{4})", first_page, re.I)
    if not month_match:
        month_match = re.search(r"BULAN\s*:\s*([A-Za-z]+)\s+TAHUN\s*:\s*(\d{4})", text, re.I)
    bulan = month_match.group(1).upper() if month_match else None
    tahun = int(month_match.group(2)) if month_match else None

    npsn_match = re.search(r"\bNPSN\s*:\s*([A-Za-z0-9.-]+)", text, re.I)
    school_match = re.search(r"Nama Sekolah\s*:\s*(.+?)(?:\n|$)", text, re.I)
    source_match = re.search(r"Sumber Dana\s*:\s*(.+?)(?:\n|$)", text, re.I)

    npsn = npsn_match.group(1).strip() if npsn_match else None
    nama_sekolah = school_match.group(1).strip() if school_match else None
    if nama_sekolah:
        nama_sekolah = re.sub(
            r"\s+Halaman\s+\d+\s+dari\s+\d+.*$", "", nama_sekolah, flags=re.I
        ).strip()
    sumber_dana = source_match.group(1).strip() if source_match else None
    month_number = MONTHS.get(bulan) if bulan else None
    period = f"{tahun}-{month_number:02d}" if tahun and month_number else None

    missing = [
        key
        for key, value in (
            ("bulan", bulan),
            ("tahun", tahun),
            ("npsn", npsn),
            ("nama_sekolah", nama_sekolah),
            ("sumber_dana", sumber_dana),
        )
        if value is None
    ]
    if bulan and month_number is None:
        missing.append("bulan_tidak_dikenal")
    if not period:
        missing.append("periode")
    if missing:
        warnings.append(
            _warning(
                "BR-IMP-010",
                "Metadata konteks sumber belum lengkap: " + ", ".join(missing),
                _source_ref(source_sha256, 1),
                rules_hash,
                observed_value=missing,
            )
        )

    page_footers: list[dict[str, Any]] = []
    for page_number, page_text in enumerate(page_texts, start=1):
        matches = list(re.finditer(r"Halaman\s+(\d+)\s+dari\s+(\d+)", page_text, re.I))
        if not matches:
            continue
        match = matches[-1]
        page_label = int(match.group(1))
        total_pages = int(match.group(2))
        page_footers.append(
            {
                "page_number": page_number,
                "page_label": page_label,
                "total_pages": total_pages,
            }
        )
        if page_label != page_number or total_pages != len(page_texts):
            warnings.append(
                _warning(
                    "BR-IMP-010",
                    "Footer halaman tidak cocok dengan jumlah halaman PDF",
                    _source_ref(source_sha256, page_number),
                    rules_hash,
                    observed_value={"page_label": page_label, "total_pages": total_pages},
                    expected_value={"page_label": page_number, "total_pages": len(page_texts)},
                )
            )

    balances: dict[str, int | None] = {
        "saldo_buku_akhir": None,
        "saldo_bank": None,
        "saldo_tunai": None,
    }
    balance_patterns = {
        "saldo_buku_akhir": r"Saldo\s+Buku\s+Kas\s+Umum\s*:\s*(.+)",
        "saldo_bank": r"-\s*Saldo\s+Bank\s*:\s*(.+)",
        "saldo_tunai": r"-\s*Saldo\s+Kas\s+Tunai\s*:\s*(.+)",
    }
    for field, pattern in balance_patterns.items():
        found = None
        for line in text.splitlines():
            match = re.search(pattern, line, re.I)
            if match:
                found = match.group(1).strip()
        if found is not None:
            try:
                balances[field] = parse_amount(found)
            except ValueError:
                warnings.append(
                    _warning(
                        "BR-IMP-008",
                        f"Nominal {field} tidak dapat diparse",
                        _source_ref(source_sha256, 1),
                        rules_hash,
                        severity=Severity.ERROR,
                        observed_value=found,
                    )
                )

    return {
        "bulan": bulan,
        "tahun": tahun,
        "period": period,
        "npsn": npsn,
        "nama_sekolah": nama_sekolah,
        "sumber_dana": sumber_dana,
        "page_footers": page_footers,
        **balances,
    }


def _parse_amount_cell(
    raw: Any,
    *,
    field: str,
    locale: str,
    source_ref: dict[str, Any],
    rules_hash: str,
    warnings: list[Finding],
) -> tuple[int | None, bool]:
    text = _ws(raw)
    if not text:
        return None, True
    try:
        return parse_amount(text, locale=locale), True
    except ValueError:
        warnings.append(
            _warning(
                "BR-IMP-008",
                f"Nominal {field} tidak dapat diparse",
                source_ref,
                rules_hash,
                severity=Severity.ERROR,
                observed_value=text,
            )
        )
        return None, False


def _parse_date_cell(
    raw: Any,
    *,
    date_formats: list[str],
    source_ref: dict[str, Any],
    rules_hash: str,
    warnings: list[Finding],
) -> tuple[str | None, bool]:
    text = _ws(raw)
    if not text:
        return None, True
    try:
        return parse_date(text, date_formats), True
    except ValueError:
        warnings.append(
            _warning(
                "BR-IMP-007",
                "Tanggal transaksi tidak dapat diparse",
                source_ref,
                rules_hash,
                severity=Severity.ERROR,
                observed_value=text,
                expected_value=list(date_formats),
            )
        )
        return None, False


def _parse_mapped_row(
    row: list[Any],
    mapping: dict[str, int],
    *,
    table_width: int,
    page_number: int,
    table_number: int,
    row_number: int,
    row_index: int,
    source_sha256: str,
    rules_hash: str,
    locale: str,
    date_formats: list[str],
    warnings: list[Finding],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    raw_cells = _raw_cells(row)
    raw_text = _raw_text(raw_cells)
    source_ref = _source_ref(source_sha256, page_number, table_number, row_number, row_index)

    if len(row) != table_width:
        warnings.append(
            _warning(
                "BR-IMP-005",
                "Jumlah kolom baris tidak sesuai header",
                source_ref,
                rules_hash,
                severity=Severity.ERROR,
                observed_value=len(row),
                expected_value=table_width,
            )
        )
        return None, {
            "row_index": row_index,
            "source_sequence": row_index,
            "page_number": page_number,
            "table_number": table_number,
            "row_number": row_number,
            "raw_cells": raw_cells,
            "raw_text": raw_text,
            "reason_code": "BR-IMP-005",
            "reason": "Jumlah kolom baris tidak sesuai header",
        }

    def cell(field: str) -> Any:
        index = mapping.get(field)
        if index is None or index >= len(row):
            return None
        return row[index]

    status_valid = True
    missing_core = [field for field in CORE_FIELDS if field not in mapping]
    if missing_core:
        status_valid = False
    date_raw = _clean_value(cell("date"))
    date_value, ok = _parse_date_cell(
        date_raw,
        date_formats=date_formats,
        source_ref=source_ref,
        rules_hash=rules_hash,
        warnings=warnings,
    )
    status_valid = status_valid and ok

    amount_values: dict[str, int | None] = {}
    amount_raws: dict[str, str | None] = {}
    for field in ("amount_in_rp", "amount_out_rp", "saldo_rp"):
        raw_value = _clean_value(cell(field))
        amount_raws[field] = raw_value
        value, ok = _parse_amount_cell(
            raw_value,
            field=field,
            locale=locale,
            source_ref=source_ref,
            rules_hash=rules_hash,
            warnings=warnings,
        )
        amount_values[field] = value
        status_valid = status_valid and ok

    kegiatan = _clean_value(cell("kegiatan"))
    rekening = _normalize_rekening(cell("rekening"))
    bukti = _clean_value(cell("bukti"))
    uraian = _clean_value(cell("uraian"))

    if not any((date_raw, kegiatan, rekening, bukti, uraian, *amount_raws.values())):
        return None, None

    has_amount = any(value is not None for value in amount_values.values())
    has_amount_raw = any(value is not None for value in amount_raws.values())
    ambiguous = False
    if date_raw is None and not has_amount_raw:
        ambiguous = True
        warnings.append(
            _warning(
                "BR-IMP-006",
                "Baris lanjutan tanpa tanggal dan nominal ditandai ambigu",
                source_ref,
                rules_hash,
                observed_value=raw_text[:200],
            )
        )
    elif date_raw is None:
        ambiguous = True
        warnings.append(
            _warning(
                "BR-IMP-006",
                "Baris transaksi tanpa tanggal",
                source_ref,
                rules_hash,
                severity=Severity.ERROR,
                observed_value=raw_text[:200],
            )
        )
    elif not has_amount:
        ambiguous = True
        warnings.append(
            _warning(
                "BR-IMP-006",
                "Baris tanpa nominal yang dapat diparse",
                source_ref,
                rules_hash,
                observed_value=raw_text[:200],
            )
        )

    if ambiguous or not status_valid:
        parse_status = "PARTIAL" if not status_valid else "AMBIGUOUS"
    else:
        parse_status = "PARSED"

    raw_row = {
        "row_index": row_index,
        "source_sequence": row_index,
        "page_number": page_number,
        "table_number": table_number,
        "row_number": row_number,
        "header_map": dict(mapping),
        "raw_cells": raw_cells,
        "raw_text": raw_text,
        "parse_status": parse_status,
        "date_raw": date_raw,
        "date": date_value,
        "kegiatan": kegiatan,
        "rekening": rekening,
        "bukti": bukti,
        "uraian": uraian,
        "amount_in_raw": amount_raws["amount_in_rp"],
        "amount_in_rp": amount_values["amount_in_rp"],
        "amount_out_raw": amount_raws["amount_out_rp"],
        "amount_out_rp": amount_values["amount_out_rp"],
        "saldo_raw": amount_raws["saldo_rp"],
        "saldo_rp": amount_values["saldo_rp"],
    }
    return raw_row, None


def _is_total_row(cells: list[Any]) -> bool:
    if any(DATE_TOKEN_RE.match(_ws(cell)) for cell in cells):
        return False
    return any(_ws(cell).upper() == "JUMLAH" for cell in cells)


def _is_closing_row(cells: list[Any]) -> bool:
    if any(DATE_TOKEN_RE.match(_ws(cell)) for cell in cells):
        return False
    joined = " ".join(_ws(cell) for cell in cells).lower()
    return any(key in joined for key in CLOSING_KEYS)


def _parse_total_row(
    row: list[Any],
    mapping: dict[str, int],
    *,
    source_ref: dict[str, Any],
    rules_hash: str,
    locale: str,
    warnings: list[Finding],
) -> dict[str, int]:
    totals: dict[str, int] = {}
    for field, key in TOTAL_FIELDS.items():
        index = mapping.get(field)
        raw = _clean_value(row[index]) if index is not None and index < len(row) else None
        if raw is None:
            continue
        try:
            value = parse_amount(raw, locale=locale)
        except ValueError:
            warnings.append(
                _warning(
                    "BR-IMP-008",
                    f"Nominal total {field} tidak dapat diparse",
                    source_ref,
                    rules_hash,
                    severity=Severity.ERROR,
                    observed_value=raw,
                )
            )
            continue
        if value is not None:
            totals[key] = value
    return totals


def _fallback_page_rows(
    page_text: str,
    *,
    page_number: int,
    start_index: int,
    source_sha256: str,
    rules_hash: str,
    locale: str,
    date_formats: list[str],
    warnings: list[Finding],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    sequence = start_index
    page_has_rows = False
    for line in page_text.splitlines():
        text = _ws(line)
        match = DATE_LINE_RE.match(text)
        if not match:
            continue
        if not page_has_rows:
            warnings.append(
                _warning(
                    "BR-IMP-009",
                    "Tabel garis tidak tersedia; fallback text layer digunakan",
                    _source_ref(source_sha256, page_number),
                    rules_hash,
                    observed_value=text[:200],
                )
            )
            page_has_rows = True
        sequence += 1
        date_raw = match.group(1)
        rest = match.group(2).strip()
        tokens = rest.split()
        source_ref = _source_ref(source_sha256, page_number, None, None, sequence)
        raw_cells = [text]
        if len(tokens) < 3:
            warnings.append(
                _warning(
                    "BR-IMP-006",
                    "Baris fallback tidak memiliki tiga nominal",
                    source_ref,
                    rules_hash,
                    severity=Severity.ERROR,
                    observed_value=text[:200],
                )
            )
            dropped.append(
                {
                    "row_index": sequence,
                    "source_sequence": sequence,
                    "page_number": page_number,
                    "table_number": None,
                    "row_number": None,
                    "raw_cells": raw_cells,
                    "raw_text": text[:500],
                    "reason_code": "BR-IMP-006",
                    "reason": "Baris fallback tidak memiliki tiga nominal",
                }
            )
            continue
        try:
            amount_in = parse_amount(tokens[-3], locale=locale)
            amount_out = parse_amount(tokens[-2], locale=locale)
            saldo = parse_amount(tokens[-1], locale=locale)
        except ValueError:
            warnings.append(
                _warning(
                    "BR-IMP-008",
                    "Nominal baris fallback tidak dapat diparse",
                    source_ref,
                    rules_hash,
                    severity=Severity.ERROR,
                    observed_value=text[:200],
                )
            )
            dropped.append(
                {
                    "row_index": sequence,
                    "source_sequence": sequence,
                    "page_number": page_number,
                    "table_number": None,
                    "row_number": None,
                    "raw_cells": raw_cells,
                    "raw_text": text[:500],
                    "reason_code": "BR-IMP-008",
                    "reason": "Nominal baris fallback tidak dapat diparse",
                }
            )
            continue
        date_value, date_ok = _parse_date_cell(
            date_raw,
            date_formats=date_formats,
            source_ref=source_ref,
            rules_hash=rules_hash,
            warnings=warnings,
        )
        fallback_uraian = " ".join(tokens[:-3]) or None
        rows.append(
            {
                "row_index": sequence,
                "source_sequence": sequence,
                "page_number": page_number,
                "table_number": None,
                "row_number": None,
                "header_map": None,
                "raw_cells": raw_cells,
                "raw_text": text[:500],
                "parse_status": "PARTIAL",
                "date_raw": date_raw,
                "date": date_value if date_ok else None,
                "kegiatan": None,
                "rekening": None,
                "bukti": None,
                "uraian": fallback_uraian,
                "amount_in_raw": tokens[-3],
                "amount_in_rp": amount_in,
                "amount_out_raw": tokens[-2],
                "amount_out_rp": amount_out,
                "saldo_raw": tokens[-1],
                "saldo_rp": saldo,
            }
        )
    return rows, dropped, sequence


def parse_pdf(
    path: str | Path,
    *,
    profile: str = DEFAULT_PROFILE,
    config: dict[str, Any] | None = None,
) -> ParseResult:
    if profile != DEFAULT_PROFILE:
        raise ValueError(f"Unsupported parser profile: {profile}")

    resolved_config = config if config is not None else load_config()
    rules_hash_value = compute_rules_hash(resolved_config)
    parser_config = resolved_config["parser"]
    max_bytes = parser_config["max_pdf_bytes"]
    max_pages = parser_config["max_pages"]
    date_formats = list(parser_config["date_formats"])
    locale = resolved_config["number_format"]["default_locale"]

    source_path = Path(path)
    if not source_path.is_file():
        raise ParserError("BR-IMP-001", "File sumber tidak ditemukan atau bukan file")
    try:
        size_bytes = source_path.stat().st_size
    except OSError as exc:
        raise ParserError("BR-IMP-001", "File sumber tidak dapat dibaca") from exc
    if size_bytes == 0:
        raise ParserError("BR-IMP-003", "PDF kosong")
    if size_bytes > max_bytes:
        raise ParserError(
            "BR-IMP-002",
            f"Ukuran PDF {size_bytes} melampaui batas {max_bytes} byte",
        )
    try:
        with source_path.open("rb") as handle:
            signature = handle.read(5)
    except OSError as exc:
        raise ParserError("BR-IMP-001", "File sumber tidak dapat dibaca") from exc
    if signature != b"%PDF-":
        raise ParserError("BR-IMP-001", "Signature PDF tidak valid")

    try:
        source_sha256 = sha256_file(source_path)
        data = source_path.read_bytes()
    except OSError as exc:
        raise ParserError("BR-IMP-001", "File sumber tidak dapat dibaca") from exc
    if len(data) != size_bytes or hashlib.sha256(data).hexdigest() != source_sha256:
        raise ParserError("BR-IMP-011", "Hash sumber berubah saat dibaca")

    warnings: list[Finding] = []
    raw_rows: list[dict[str, Any]] = []
    dropped_rows: list[dict[str, Any]] = []
    expected_totals: dict[str, int] = {}
    page_texts: list[str] = []
    sequence = 0
    counts = {
        "table_header_rows": 0,
        "repeated_header_rows": 0,
        "total_rows": 0,
        "empty_rows": 0,
        "closing_rows": 0,
    }

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            page_count = len(pdf.pages)
            if page_count > max_pages:
                raise ParserError(
                    "BR-IMP-002",
                    f"Jumlah halaman PDF {page_count} melampaui batas {max_pages}",
                )
            page_texts = [(page.extract_text() or "") for page in pdf.pages]
            if not any(page_text.strip() for page_text in page_texts):
                raise ParserError("BR-IMP-003", "PDF tidak memiliki text layer atau isi teks")

            metadata = _extract_metadata(page_texts, source_sha256, rules_hash_value, warnings)
            current_mapping: dict[str, int] | None = None

            for page_number, (page, page_text) in enumerate(zip(pdf.pages, page_texts), start=1):
                page_had_table = False
                page_had_table_data = False
                page_had_dropped = False
                tables = page.extract_tables() or []
                for table_number, table in enumerate(tables, start=1):
                    rows = [row for row in (table or []) if row is not None]
                    if not rows:
                        continue
                    page_had_table = True
                    first_row = rows[0]
                    mapping = _map_header(first_row)
                    start_index = 0
                    table_width = len(first_row)
                    if mapping is not None:
                        current_mapping = mapping
                        table_width = len(first_row)
                        counts["table_header_rows"] += 1
                        missing = [field for field in ALL_FIELDS if field not in mapping]
                        if missing:
                            missing_core = [field for field in missing if field in CORE_FIELDS]
                            warnings.append(
                                _warning(
                                    "BR-IMP-004",
                                    "Kolom header tidak dikenali atau tidak tersedia: " + ", ".join(missing),
                                    _source_ref(source_sha256, page_number, table_number, 1),
                                    rules_hash_value,
                                    severity=Severity.ERROR if missing_core else Severity.WARNING,
                                    observed_value=missing,
                                    expected_value=list(ALL_FIELDS),
                                )
                            )
                        start_index = 1
                        if len(rows) > 1 and _is_numeric_header(rows[1]):
                            counts["repeated_header_rows"] += 1
                            start_index = 2
                    elif _is_numeric_header(first_row):
                        counts["repeated_header_rows"] += 1
                        start_index = 1
                        mapping = current_mapping
                        if mapping is None:
                            warnings.append(
                                _warning(
                                    "BR-IMP-004",
                                    "Header angka tidak dapat dipetakan ke kolom",
                                    _source_ref(source_sha256, page_number, table_number, 1),
                                    rules_hash_value,
                                    observed_value=_raw_cells(first_row),
                                )
                            )
                    elif _looks_like_header(first_row):
                        counts["table_header_rows"] += 1
                        start_index = 1
                        mapping = None
                        warnings.append(
                            _warning(
                                "BR-IMP-004",
                                "Header tabel tidak dikenali",
                                _source_ref(source_sha256, page_number, table_number, 1),
                                rules_hash_value,
                                observed_value=_raw_cells(first_row),
                            )
                        )
                    else:
                        mapping = current_mapping
                        if mapping is None:
                            warnings.append(
                                _warning(
                                    "BR-IMP-004",
                                    "Header tabel tidak dikenali",
                                    _source_ref(source_sha256, page_number, table_number, 1),
                                    rules_hash_value,
                                    observed_value=_raw_cells(first_row),
                                )
                            )

                    effective_mapping = mapping or current_mapping
                    for local_index, row in enumerate(rows[start_index:], start=start_index + 1):
                        cells = _raw_cells(row)
                        if _is_numeric_header(row):
                            counts["repeated_header_rows"] += 1
                            continue
                        if _is_total_row(row):
                            counts["total_rows"] += 1
                            if effective_mapping is not None:
                                totals = _parse_total_row(
                                    row,
                                    effective_mapping,
                                    source_ref=_source_ref(
                                        source_sha256, page_number, table_number, local_index
                                    ),
                                    rules_hash=rules_hash_value,
                                    locale=locale,
                                    warnings=warnings,
                                )
                                expected_totals.update(totals)
                            else:
                                warnings.append(
                                    _warning(
                                        "BR-IMP-004",
                                        "Baris Jumlah tidak dapat dipetakan",
                                        _source_ref(
                                            source_sha256, page_number, table_number, local_index
                                        ),
                                        rules_hash_value,
                                        severity=Severity.ERROR,
                                        observed_value=cells,
                                    )
                                )
                            continue
                        if all(not _ws(cell) for cell in row):
                            counts["empty_rows"] += 1
                            continue
                        if _is_closing_row(row):
                            counts["closing_rows"] += 1
                            continue
                        sequence += 1
                        if effective_mapping is None:
                            raw_text = _raw_text(cells)
                            warnings.append(
                                _warning(
                                    "BR-IMP-004",
                                    "Baris tidak dapat dipetakan karena header tidak dikenal",
                                    _source_ref(
                                        source_sha256, page_number, table_number, local_index, sequence
                                    ),
                                    rules_hash_value,
                                    severity=Severity.ERROR,
                                    observed_value=raw_text[:200],
                                )
                            )
                            dropped_rows.append(
                                {
                                    "row_index": sequence,
                                    "source_sequence": sequence,
                                    "page_number": page_number,
                                    "table_number": table_number,
                                    "row_number": local_index,
                                    "raw_cells": cells,
                                    "raw_text": raw_text[:500],
                                    "reason_code": "BR-IMP-004",
                                    "reason": "Header tabel tidak dikenali",
                                }
                            )
                            page_had_dropped = True
                            continue
                        raw_row, dropped = _parse_mapped_row(
                            row,
                            effective_mapping,
                            table_width=table_width,
                            page_number=page_number,
                            table_number=table_number,
                            row_number=local_index,
                            row_index=sequence,
                            source_sha256=source_sha256,
                            rules_hash=rules_hash_value,
                            locale=locale,
                            date_formats=date_formats,
                            warnings=warnings,
                        )
                        if raw_row is not None:
                            raw_rows.append(raw_row)
                            page_had_table_data = True
                        elif dropped is not None:
                            dropped_rows.append(dropped)
                            page_had_dropped = True
                        else:
                            sequence -= 1

                if not page_had_table_data and not page_had_dropped and page_text.strip():
                    fallback_rows, fallback_dropped, sequence = _fallback_page_rows(
                        page_text,
                        page_number=page_number,
                        start_index=sequence,
                        source_sha256=source_sha256,
                        rules_hash=rules_hash_value,
                        locale=locale,
                        date_formats=date_formats,
                        warnings=warnings,
                    )
                    if fallback_rows or fallback_dropped:
                        raw_rows.extend(fallback_rows)
                        dropped_rows.extend(fallback_dropped)

            if not raw_rows and not dropped_rows and not page_texts:
                raise ParserError("BR-IMP-004", "Struktur BKU tidak dikenali")
            if not raw_rows and not dropped_rows and not any(
                "TANGGAL" in page_text.upper() or "JUMLAH" in page_text.upper()
                for page_text in page_texts
            ):
                raise ParserError("BR-IMP-004", "Struktur BKU tidak dikenali")
            if not raw_rows and not dropped_rows and not expected_totals:
                raise ParserError("BR-IMP-004", "Header/tabel BKU tidak dikenali")

            after_sha256 = sha256_file(source_path)
            if after_sha256 != source_sha256:
                raise ParserError("BR-IMP-011", "Hash sumber berubah setelah parsing")

            processing_context = {
                "parser_profile_id": profile,
                "parser_version": PARSER_VERSION,
                "rules_hash": rules_hash_value,
                "ruleset_name": resolved_config["ruleset"]["name"],
                "ruleset_version": resolved_config["ruleset"]["version"],
                "locale": locale,
                "date_formats": date_formats,
                "processed_at": datetime.now(timezone.utc).isoformat(),
                "row_accounting": {
                    "candidate_rows": len(raw_rows) + len(dropped_rows),
                    "raw_rows": len(raw_rows),
                    "dropped_rows": len(dropped_rows),
                    "ambiguous_rows": sum(
                        1 for raw_row in raw_rows if raw_row.get("parse_status") == "AMBIGUOUS"
                    ),
                    **counts,
                },
            }
            return ParseResult(
                source_sha256=source_sha256,
                parser_version=PARSER_VERSION,
                metadata=metadata,
                raw_rows=raw_rows,
                expected_totals=expected_totals,
                parse_warnings=warnings,
                dropped_rows=dropped_rows,
                page_count=page_count,
                processing_context=processing_context,
            )
    except ParserError:
        raise
    except Exception as exc:
        raise ParserError(
            "BR-IMP-003",
            f"PDF rusak atau tidak dapat dibaca: {type(exc).__name__}",
        ) from exc
