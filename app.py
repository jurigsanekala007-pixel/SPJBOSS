from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import streamlit as st

from src.archive import safe_filename
from src.pipeline import process_pdf
from src.workbench import build_workbench


def workspace_paths() -> dict[str, Path | None]:
    return {
        "db": Path(os.getenv("SPJBOS_DB_PATH", "data/spjbos.sqlite")),
        "exports": Path(os.getenv("SPJBOS_EXPORT_DIR", "exports")),
        "archives": Path(os.getenv("SPJBOS_ARCHIVE_DIR", "archives")),
    }


def process_uploaded_file(
    uploaded_file: Any,
    *,
    db_path: str | Path | None = None,
    export_dir: str | Path | None = None,
    archive_dir: str | Path | None = None,
) -> Any:
    paths = workspace_paths()
    target_db = Path(db_path) if db_path is not None else paths["db"]
    target_exports = Path(export_dir) if export_dir is not None else paths["exports"]
    target_archives = Path(archive_dir) if archive_dir is not None else paths["archives"]

    original_name = safe_filename(getattr(uploaded_file, "name", "uploaded.pdf"), default="uploaded.pdf")
    data = uploaded_file.read()
    with tempfile.TemporaryDirectory(prefix="spjbos-upload-") as temp_dir:
        source_path = Path(temp_dir) / original_name
        source_path.write_bytes(data)
        return process_pdf(
            source_path,
            db_path=target_db,
            export_dir=target_exports,
            archive_dir=target_archives,
        )


def _render_metrics(summary: dict[str, Any]) -> None:
    columns = st.columns(5)
    metrics = [
        ("Penerimaan", summary.get("total_penerimaan")),
        ("Pengeluaran", summary.get("total_pengeluaran")),
        ("Saldo Awal", summary.get("saldo_awal_total")),
        ("Saldo Akhir", summary.get("saldo_akhir")),
        ("BPU Murni", summary.get("belanja_bpu_murni")),
    ]
    for column, (label, value) in zip(columns, metrics):
        column.metric(label, f"{value:,}" if isinstance(value, int) else str(value))


def render_result(result: Any) -> None:
    validation = result.validation_result
    if validation is None:
        st.error("Hasil validasi tidak tersedia.")
        return

    status = validation.status.value
    if status == "PASS":
        st.success(f"Validasi PASS — {validation.summary['final_output_gate']['decision']}")
    elif status == "WARN":
        st.warning(f"Validasi WARN — {validation.summary['final_output_gate']['decision']}")
    else:
        st.error(f"Validasi FAIL — {validation.summary['final_output_gate']['decision']}")

    _render_metrics(result.summary)

    st.caption(
        f"Source SHA-256: `{result.source_sha256}` · "
        f"Rules: `{result.rules_hash}` · "
        f"Export: {result.export_status}"
    )

    workbench = build_workbench(result)
    tab_ringkasan, tab_temuan, tab_detail, tab_grup, tab_pajak, tab_unduhan = st.tabs(
        ["Ringkasan", "Temuan", "Detail", "Grup", "Pajak", "Unduhan"]
    )

    with tab_ringkasan:
        st.json(validation.summary)
        st.json(validation.reconciliation_summary)

    with tab_temuan:
        findings = workbench["findings"]
        st.caption(f"{len(findings)} temuan")
        if findings:
            st.dataframe(findings, use_container_width=True, hide_index=True)
        else:
            st.write("Tidak ada temuan.")

    with tab_detail:
        st.dataframe(workbench["details"], use_container_width=True, hide_index=True)

    with tab_grup:
        st.dataframe(workbench["groups"], use_container_width=True, hide_index=True)

    with tab_pajak:
        st.dataframe(workbench["tax_controls"], use_container_width=True, hide_index=True)

    with tab_unduhan:
        for output_ref in result.output_refs:
            if output_ref.startswith("manifest_sha256:"):
                st.caption(output_ref)
                continue
            path = Path(output_ref)
            if not path.is_file():
                continue
            st.download_button(
                label=f"Unduh {path.name}",
                data=path.read_bytes(),
                file_name=path.name,
                mime="application/octet-stream",
                key=f"download-{path.name}-{len(result.output_refs)}",
            )


def main() -> None:
    st.set_page_config(page_title="SPJBOS", layout="wide")
    st.title("SPJBOS — BKU Umum")
    st.caption("Parser → normalizer → validator → registry → draf ekspor/arsip dalam satu jalur.")

    with st.sidebar:
        st.header("Penyimpanan")
        paths = workspace_paths()
        st.text_input("Database", value=str(paths["db"]), disabled=True)
        st.text_input("Ekspor", value=str(paths["exports"]), disabled=True)
        st.text_input("Arsip", value=str(paths["archives"]), disabled=True)
        st.caption("Atur lewat environment SPJBOS_DB_PATH, SPJBOS_EXPORT_DIR, SPJBOS_ARCHIVE_DIR.")

    uploaded = st.file_uploader("Unggah PDF BKU Umum", type=["pdf"])
    create_archive = st.checkbox("Buat arsip draf setelah proses", value=False)

    if uploaded is not None and st.button("Proses PDF", type="primary"):
        with st.spinner("Memproses PDF..."):
            paths = workspace_paths()
            result = process_uploaded_file(
                uploaded,
                db_path=paths["db"],
                export_dir=paths["exports"],
                archive_dir=paths["archives"] if create_archive else None,
            )
        st.session_state["spjbos_result"] = result

    result = st.session_state.get("spjbos_result")
    if result is not None:
        render_result(result)
    else:
        st.info("Unggah PDF lalu klik Proses PDF. Output final/arsip final tetap mengikuti gate.")


if __name__ == "__main__":
    main()
