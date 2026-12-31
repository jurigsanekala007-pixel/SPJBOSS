from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from pathlib import Path
from typing import Sequence

BLANK_VALUES = {"", "-", "—", "–", "NULL", "NONE"}

_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _strip_currency(text: str) -> str:
    stripped = text.strip()
    if stripped.lower().startswith("rp"):
        stripped = stripped[2:].lstrip(" .")
    return stripped


def _extract_sign(text: str) -> tuple[str, bool]:
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    if text.startswith("-"):
        if negative:
            raise ValueError("Duplicate negative sign")
        negative = True
        text = text[1:].strip()
    elif text.endswith("-"):
        if negative:
            raise ValueError("Duplicate negative sign")
        negative = True
        text = text[:-1].strip()
    if "-" in text or text.startswith("+"):
        raise ValueError("Unsupported sign")
    return text, negative


def _parse_grouped_integer(digits: str, thousands: str) -> int:
    if thousands in digits:
        groups = digits.split(thousands)
        if len(groups[0]) not in (1, 2, 3):
            raise ValueError("Invalid thousands grouping")
        if any(not group.isdigit() for group in groups):
            raise ValueError("Invalid number")
        if any(len(group) != 3 for group in groups[1:]):
            raise ValueError("Invalid thousands grouping")
        return int("".join(groups))
    if not digits.isdigit():
        raise ValueError("Invalid number")
    return int(digits)


def parse_amount(raw: str | int | None, *, locale: str = "id_ID") -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("Boolean is not an amount")
    if isinstance(raw, int):
        return raw
    if not isinstance(raw, str):
        raise ValueError("Amount must be string or integer")

    text = raw.strip()
    if text.upper() in BLANK_VALUES:
        return None
    text = _strip_currency(text)
    if not text or text.upper() in BLANK_VALUES:
        return None

    text = re.sub(r"\s+", "", text)
    text, negative = _extract_sign(text)
    if not text:
        raise ValueError("Missing amount digits")

    if locale == "id_ID":
        thousands, decimal = ".", ","
    elif locale == "en_US":
        thousands, decimal = ",", "."
    else:
        raise ValueError(f"Unsupported locale: {locale}")

    if any(ch not in "0123456789.," for ch in text):
        raise ValueError("Invalid characters in amount")
    if not any(ch.isdigit() for ch in text):
        raise ValueError("Missing amount digits")

    if thousands in text and decimal in text:
        if text.rfind(thousands) > text.rfind(decimal):
            raise ValueError("Separators out of order")
        integer_part, decimal_part = text.rsplit(decimal, 1)
        if not integer_part:
            raise ValueError("Missing integer part")
        if not decimal_part.isdigit() or set(decimal_part) != {"0"}:
            raise ValueError("Non-integer rupiah amount")
        magnitude = _parse_grouped_integer(integer_part, thousands)
    elif decimal in text:
        parts = text.split(decimal)
        if len(parts) != 2:
            raise ValueError("Multiple decimal separators")
        left, right = parts
        if not left.isdigit() or not right.isdigit():
            raise ValueError("Invalid number")
        if thousands == "," and len(right) == 3:
            raise ValueError("Ambiguous separator")
        if locale == "id_ID" and len(right) == 3:
            raise ValueError("Ambiguous separator")
        if set(right) != {"0"}:
            raise ValueError("Non-integer rupiah amount")
        magnitude = int(left)
    elif thousands in text:
        magnitude = _parse_grouped_integer(text, thousands)
    else:
        if not text.isdigit():
            raise ValueError("Invalid number")
        magnitude = int(text)

    return -magnitude if negative else magnitude


def parse_date(raw: str | None, formats: Sequence[str] = ("%d-%m-%Y",)) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text or text in BLANK_VALUES:
        return None
    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt).date()
            return parsed.isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized or impossible date: {raw!r}")


def date_in_period(iso_date: str | None, year: int, month: int) -> bool:
    if iso_date is None:
        return False
    try:
        parsed = date.fromisoformat(iso_date)
    except ValueError:
        return False
    return parsed.year == year and parsed.month == month


def normalize_identifier(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text or text in BLANK_VALUES:
        return None
    return text


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_join(root: str | Path, *parts: str | Path) -> Path:
    root_path = Path(root).resolve()
    candidate = Path(*parts)
    if candidate.is_absolute():
        raise ValueError("Absolute path is not allowed")
    for part in candidate.parts:
        if part in ("..", "") or ":" in part:
            raise ValueError("Unsafe path component")
        stem = part.split(".")[0].upper()
        if stem in _RESERVED_WINDOWS_NAMES:
            raise ValueError("Reserved filename is not allowed")
    target = (root_path / candidate).resolve()
    try:
        target.relative_to(root_path)
    except ValueError as exc:
        raise ValueError("Path escapes workspace root") from exc
    return target


def escape_formula(value: str) -> str:
    if not value:
        return value
    first = value[0]
    if first in ("=", "+", "-", "@", "\t", "\r") or ord(first) < 32:
        return "'" + value
    stripped = value.lstrip(" \t\r\n\v\f")
    if stripped and stripped[0] in ("=", "+", "-", "@"):
        return "'" + value
    return value
