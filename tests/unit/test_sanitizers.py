import hashlib

import pytest

from src.sanitizers import (
    date_in_period,
    escape_formula,
    normalize_identifier,
    parse_amount,
    parse_date,
    safe_join,
    sha256_file,
)


def test_parse_amount_id_locale():
    assert parse_amount("0") == 0
    assert parse_amount("1.234.567") == 1234567
    assert parse_amount("1.234.567,00") == 1234567
    assert parse_amount("Rp 12.000") == 12000
    assert parse_amount("Rp. 12.000") == 12000
    assert parse_amount("1 234") == 1234
    assert parse_amount("1.234.567.890") == 1234567890
    assert parse_amount(42) == 42


def test_parse_amount_signs_and_blanks():
    assert parse_amount("-250.000") == -250000
    assert parse_amount("250.000-") == -250000
    assert parse_amount("(250.000)") == -250000
    assert parse_amount("") is None
    assert parse_amount("-") is None
    assert parse_amount(None) is None
    assert parse_amount("NULL") is None


def test_parse_amount_rejects_bad_values():
    with pytest.raises(ValueError):
        parse_amount("1,234")
    with pytest.raises(ValueError):
        parse_amount("1.234,50")
    with pytest.raises(ValueError):
        parse_amount("12.34")
    with pytest.raises(ValueError):
        parse_amount("abc")
    with pytest.raises(ValueError):
        parse_amount("--1")
    with pytest.raises(ValueError):
        parse_amount("1", locale="fr_FR")


def test_parse_amount_en_locale():
    assert parse_amount("1,234,567.00", locale="en_US") == 1234567
    assert parse_amount("1,234", locale="en_US") == 1234
    assert parse_amount("-1,234.00", locale="en_US") == -1234
    with pytest.raises(ValueError):
        parse_amount("1,234.50", locale="en_US")


def test_parse_date_and_period():
    assert parse_date("31-08-2026") == "2026-08-31"
    assert parse_date("") is None
    assert parse_date(None) is None
    with pytest.raises(ValueError):
        parse_date("31-02-2026")
    assert date_in_period("2026-08-31", 2026, 8)
    assert not date_in_period("2026-09-01", 2026, 8)
    assert not date_in_period("bad", 2026, 8)


def test_identifier_keeps_text_and_leading_zero():
    assert normalize_identifier("00123") == "00123"
    assert normalize_identifier("  00123 ") == "00123"
    assert normalize_identifier("BPU001") == "BPU001"
    assert normalize_identifier("") is None
    assert normalize_identifier("-") is None


def test_safe_join(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    assert safe_join(root, "a", "b.txt") == (root / "a" / "b.txt").resolve()
    for bad in ("../x", "a/../../x", "C:\\temp\\x", "CON", "a:stream"):
        with pytest.raises(ValueError):
            safe_join(root, bad)


def test_hash_and_formula_escape(tmp_path):
    file_path = tmp_path / "data.bin"
    file_path.write_bytes(b"spjbos")
    assert sha256_file(file_path) == hashlib.sha256(b"spjbos").hexdigest()

    for value in ("=SUM(1,2)", "+1", "-1", "@cmd", "\t=1", "\r=1", " =1"):
        assert escape_formula(value).startswith("'")
    assert escape_formula("teks biasa") == "teks biasa"
    assert escape_formula("") == ""
