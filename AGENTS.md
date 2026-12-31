# AGENTS.md

## Repository state
- SPJBOS baseline being rebuilt in this workspace from `doc/*.md` specifications and `bahan pelatihan app/` reference documents.
- Current scaffold: `pyproject.toml`, `config/rules_arkas.yaml`, `src/schemas.py`, `src/contracts/`, `src/application/`, `tests/`, `verify_local.py`. Parser/normalizer/validator/persistence not built yet.
- `bahan pelatihan app/` is read-only local reference data: 13 BKU Umum PDFs, 5 BKU Pajak PDFs, 1 Pos tax-receipt PDF, 1 PBJ XLSX. Never modify/rename/overwrite these files. Gitignored and excluded from public repo because originals contain school/person identifiers.
- Docs are written in **Indonesian** and are all v1.0 drafts dated 30–31 Dec 2026. Keep edits in Indonesian, preserve UTF-8 and each document's front-matter, status tables, traceability, and change history.

## Which doc is authoritative for what
- `doc/PRD.md` — product scope, capabilities, priorities.
- `doc/BUSINESS_PROCESS_FLOW.md` — business workflow.
- `doc/SRS.md` — numbered requirements and verification IDs.
- `doc/MASTER_TECHNICAL_ARCHITECTURE.md` — module boundaries, tech constraints, data flow.
- `doc/SOFTWARE_ARCHITECTURE_DESIGN.md` — component contracts and responsibilities.
- `doc/ERD.md`, `doc/DATABASE_DESIGN.md`, `doc/DATA_DICTIONARY.md` — target data model, fields, metric definitions.
- `doc/VALIDATION_BUSINESS_RULES.md` — single source for validation rules, formulas, classifications, blocking codes, override policy.
- `doc/SECURITY_AUDIT_SPEC.md` — security, audit trail, backup/restore requirements.
- `doc/TEST_STRATEGY.md` — test levels, fixtures, gates.
- `doc/DEVELOPMENT_ROADMAP.md` — phases F0–F8, increment status, approval gates, decision register (`DEC-001`–`DEC-017`).
- `doc/Rencana_Induk_Pengembangan_SPJBOS.md` — secondary summary only; it has known snapshot drift (e.g. its P0-1 note conflicts with itself). Prefer the roadmap and domain docs when they disagree.

## Status vocabulary (do not misuse)
- Capability status: `EXISTING`, `PARTIAL`, `PLANNED`, `TBD`, `LEGACY`. A `PLANNED` table/module must never be described as implemented.
- Work status: `DONE_REPORTED` (reported done, evidence still to be verified) is **not** `APPROVED`. Open items like P1-6 (locale) are still `PLANNED / OPEN`; P1-5 needs end-to-end schema verification.
- Test counts quoted in docs come from different increment snapshots (e.g. full suite 125 vs 116 vs 144/8 skip). Never sum or present them as current results.
- `EXISTING`/docs are drafts and do not authorize changing code or database.

## Non-negotiable domain constraints when writing/updating specs
- Original PDF BKU and evidence files are never overwritten; corrections are traceable revisions/overrides.
- Database changes are additive: keep legacy `documents` table and unique key `(sha256_pdf, rules_hash)`, keep existing `id_grup`; migrations only on a copy with backup, schema version, and rollback/restore procedure.
- Money is stored as integer rupiah; codes, receipt numbers, NPSN, NIP, and identifiers stay strings.
- No silent row drops: unparsed/ambiguous rows become reviewable findings.
- Validation status (`PASS`/`WARN`/`FAIL`) is independent of workflow status (`DRAFT`/`MENUNGGU_REVIEW`/`TERVERIFIKASI`/`TERKUNCI`). `FAIL` blocks final output; `WARN` handling is `TBD` (default hold), so `WARN` final/archive features are `BLOCKED_TBD`.
- Keep one financial formula/metric definition shared by Streamlit, CLI, workbench, exporters, and storage. Never alter fixtures, `blocking_codes`, severity, or tolerances just to make tests pass.
- No ARKAS write-back; SHA-256 is byte integrity, not authenticity; do not add PostgreSQL/FastAPI/React/Redis/Docker/cloud/microservices without a real problem, ADR, and migration plan.
- Open decisions in `DEC-001`–`DEC-017` are unresolved; dependent outputs stay draft/blocked/configurable.
- Changes affecting scope, requirements, schema, or contracts must update every affected doc in the 12-pack, plus roadmap decision/status as needed.

## Commands and environment
- On this machine `python` is not on PATH. Use `py -3` (Python 3.14.6).
- Run tests: `py -3 -m pytest -q`; single test: `py -3 -m pytest tests/unit/test_x.py::test_case -q`; local gate: `py -3 verify_local.py`.
- Target layout per `doc/SOFTWARE_ARCHITECTURE_DESIGN.md`: `app.py`, `cli.py`, `src/` (`parser_pdf.py`, `normalizer_bku.py`, `validator.py`, `pipeline.py`, `exporters.py`, `storage_sqlite.py`, `archive.py`, `workbench.py`, `config_loader.py`, `sanitizers.py`, `schemas.py`), `config/rules_arkas.yaml`, `tests/`, `verify_local.py`.
- Golden reference: `BKU AGUSTUS 26.pdf` 36 rows / total in 61.479.200 / out 16.969.500 / saldo 44.509.700; `BKU SEPTEMBER 26.pdf` 57 rows / in 49.540.900 / out 13.151.000 / saldo 36.389.900. Use only for matching fixture/ruleset; never hardcode across documents.
- Increment gates require targeted test, full suite on the same commit, golden fixtures (Agustus/September), `verify_local.py`, security/privacy/recovery impact, and reviewer decision.
