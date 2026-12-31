from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[2]
PDF = ROOT / "tests" / "fixtures" / "synthetic" / "synthetic_valid_single.pdf"


def test_streamlit_app_renders_initial_state(monkeypatch, tmp_path):
    monkeypatch.setenv("SPJBOS_DB_PATH", str(tmp_path / "app.sqlite"))
    monkeypatch.setenv("SPJBOS_EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("SPJBOS_ARCHIVE_DIR", str(tmp_path / "archives"))

    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()

    assert not app.exception
    assert "SPJBOS" in app.title[0].value
    assert app.file_uploader
    assert "Unggah PDF" in app.file_uploader[0].label


def test_streamlit_app_processes_upload_through_pipeline(monkeypatch, tmp_path):
    monkeypatch.setenv("SPJBOS_DB_PATH", str(tmp_path / "app.sqlite"))
    monkeypatch.setenv("SPJBOS_EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("SPJBOS_ARCHIVE_DIR", str(tmp_path / "archives"))

    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    pdf_bytes = PDF.read_bytes()
    app.file_uploader[0].set_value(
        ("synthetic_valid_single.pdf", pdf_bytes, "application/pdf")
    ).run()

    process_button = next(button for button in app.button if "Proses PDF" in button.label)
    process_button.click().run()

    assert not app.exception
    assert app.success
    assert "PASS" in app.success[0].value
    assert (tmp_path / "app.sqlite").is_file()
    exports = list((tmp_path / "exports").glob("*.xlsx"))
    assert len(exports) == 1
