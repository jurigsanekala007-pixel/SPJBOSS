import io
import zipfile
from pathlib import Path

import pytest

from src.archive import (
    ArchiveError,
    ArchiveFile,
    create_archive_bundle,
    validate_arcname,
    verify_archive_bundle,
)
from src.exporters import safe_cell_value


def test_formula_safe_value_keeps_integers_and_escapes_string_triggers():
    assert safe_cell_value(1_234_567) == 1_234_567
    assert safe_cell_value(-5_000) == -5_000
    assert safe_cell_value("=1+1").startswith("'=")
    assert safe_cell_value("  \t@SUM(A1)").startswith("'")
    assert safe_cell_value("\r+1+1").startswith("'")
    assert safe_cell_value("-5000").startswith("'-")
    assert safe_cell_value("teks biasa") == "teks biasa"


def test_arcname_rejects_traversal_absolute_and_duplicate():
    assert validate_arcname("source/file.pdf") == "source/file.pdf"
    with pytest.raises(ArchiveError):
        validate_arcname("../evil.pdf")
    with pytest.raises(ArchiveError):
        validate_arcname("/absolute/evil.pdf")
    with pytest.raises(ArchiveError):
        validate_arcname("C:/evil.pdf")
    with pytest.raises(ArchiveError):
        validate_arcname("source/../../evil.pdf")


def test_archive_rejects_empty_manifest(tmp_path):
    with pytest.raises(ArchiveError):
        create_archive_bundle(tmp_path / "empty.zip", [])


def test_archive_rejects_duplicate_and_missing_source(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    with pytest.raises(ArchiveError):
        create_archive_bundle(
            tmp_path / "dup.zip",
            [
                ArchiveFile(source, "same.txt", "OTHER"),
                ArchiveFile(source, "same.txt", "OTHER"),
            ],
        )
    with pytest.raises(ArchiveError):
        create_archive_bundle(
            tmp_path / "missing.zip",
            [ArchiveFile(tmp_path / "missing.txt", "missing.txt", "OTHER")],
        )


def test_archive_roundtrip_and_detects_extra_tamper_and_traversal(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("konten asli", encoding="utf-8")
    archive_path = tmp_path / "bundle.zip"

    created = create_archive_bundle(
        archive_path,
        [ArchiveFile(source, "source/source.txt", "SOURCE")],
        metadata={"scope": ["TEST"]},
        validation_status="PASS",
        rules_hash="r" * 64,
    )
    verified = verify_archive_bundle(archive_path)
    assert verified["manifest_sha256"] == created["manifest_sha256"]
    assert verified["file_count"] == 2

    with zipfile.ZipFile(archive_path, "a") as bundle:
        bundle.writestr("extra.txt", "tidak tercatat")
    with pytest.raises(ArchiveError, match="tidak tercatat"):
        verify_archive_bundle(archive_path)

    clean_for_tamper = tmp_path / "clean-for-tamper.zip"
    create_archive_bundle(
        clean_for_tamper,
        [ArchiveFile(source, "source/source.txt", "SOURCE")],
        validation_status="PASS",
        rules_hash="r" * 64,
    )
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(clean_for_tamper, "r") as original:
        with zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as replacement:
            for item in original.infolist():
                data = original.read(item.filename)
                if item.filename == "source/source.txt":
                    data = b"konten diubah"
                replacement.writestr(item, data)
    with pytest.raises(ArchiveError, match="(Hash|Ukuran) file"):
        verify_archive_bundle(tampered)

    traversal = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal, "w") as bundle:
        bundle.writestr("../evil.txt", b"evil")
    with pytest.raises(ArchiveError):
        verify_archive_bundle(traversal)

    no_manifest = tmp_path / "no-manifest.zip"
    with zipfile.ZipFile(no_manifest, "w") as bundle:
        bundle.writestr("source.txt", b"x")
    with pytest.raises(ArchiveError, match="manifest"):
        verify_archive_bundle(no_manifest)


def test_final_archive_gate_blocks_fail_and_warn(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("x", encoding="utf-8")
    with pytest.raises(Exception):
        create_archive_bundle(
            tmp_path / "fail-final.zip",
            [ArchiveFile(source, "source.txt", "SOURCE")],
            validation_status="FAIL",
            final=True,
            verified=True,
        )
    with pytest.raises(Exception):
        create_archive_bundle(
            tmp_path / "warn-final.zip",
            [ArchiveFile(source, "source.txt", "SOURCE")],
            validation_status="WARN",
            final=True,
            verified=True,
        )
