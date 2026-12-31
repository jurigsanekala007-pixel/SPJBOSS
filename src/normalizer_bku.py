from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from src.config_loader import load_config, rules_hash as compute_rules_hash
from src.contracts import Finding, NormalizedDataset, ParseResult
from src.schemas import FindingStage, Severity

NORMALIZER_VERSION = "0.1.0-baseline"
METRIC_DEFINITIONS_VERSION = "0.1.0-baseline"
FINGERPRINT_VERSION = "row-v1"
GROUP_KEY_VERSION = "v1"

ENTRY_TYPES = (
    "SALDO_AWAL",
    "PENERIMAAN",
    "BELANJA",
    "MUTASI_KAS",
    "PAJAK",
    "PAJAK_BUNGA",
    "BUNGA",
    "KOREKSI",
    "LAINNYA",
)

ACCOUNT_CODE_RE = re.compile(r"^\d{1}\.\d{1}\.\d{2}\.\d{2}\.\d{2}\.\d{4}$")
OPENING_BALANCE_RE = re.compile(
    r"^\s*saldo\s+(awal|bank|tunai|kas)\b|\bsaldo\s+awal\b", re.I
)
BUNGA_RE = re.compile(r"\b(bunga|jasa\s+giro)\b", re.I)
PAJAK_START_RE = re.compile(r"^(pajak|pph|ppn|pbb|sspd)\b", re.I)
PAJAK_ACTION_RE = re.compile(
    r"^(terima|penerimaan|setor|setoran|pemotongan|penyetoran)\b"
    r".*\b(pajak|pph|ppn|pbb|sspd)\b",
    re.I,
)
PAJAK_TOKEN_RE = re.compile(r"\b(pajak|pph|ppn|pbb|sspd)\b", re.I)
MUTASI_RE = re.compile(
    r"\b(tarik\s+tunai|setor\s+tunai|pergeseran\s+uang|mutasi|pindah\s+buku|"
    r"transfer\s+(kas|bank)|penarikan\s+tunai|penyetoran\s+tunai)\b",
    re.I,
)
KOREKSI_RE = re.compile(r"\b(koreksi|retur|pembetulan|pengembalian|refund)\b", re.I)
PENERIMAAN_RE = re.compile(
    r"\b(terima|penerimaan|pendapatan|hibah|bantuan|dana\s+masuk)\b", re.I
)
BELANJA_RE = re.compile(
    r"\b(belanja|beban|pengeluaran|pembelian|biaya|honor|perjalanan|konsumsi|"
    r"sewa|jasa|alat|bahan|kertas)\b",
    re.I,
)
BPU_RECEIPT_RE = re.compile(r"^BPU", re.I)
PPh_RE = re.compile(r"\bPPh\s*(?:Pasal\s*)?(\d+)\b", re.I)
PPN_RE = re.compile(r"\bPPN\b", re.I)


def _ws(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _source_ref(row: dict[str, Any], source_sha256: str) -> dict[str, Any]:
    ref: dict[str, Any] = {"source_sha256": source_sha256}
    for key in ("page_number", "table_number", "row_number", "row_index"):
        if row.get(key) is not None:
            ref[key] = row[key]
    return ref


def _finding(
    code: str,
    message: str,
    *,
    severity: Severity,
    source_ref: dict[str, Any],
    rules_hash: str,
    entity_ref: dict[str, Any] | None = None,
    observed_value: Any = None,
    expected_value: Any = None,
) -> Finding:
    return Finding(
        code=code,
        severity=severity,
        message=message,
        stage=FindingStage.NORMALIZER,
        source_ref=source_ref,
        entity_ref=entity_ref,
        observed_value=observed_value,
        expected_value=expected_value,
        rules_hash=rules_hash,
    )


def _row_fingerprint(row: dict[str, Any], source_sha256: str) -> str:
    payload = {
        "fingerprint_version": FINGERPRINT_VERSION,
        "source_sha256": source_sha256,
        "page_number": row.get("page_number"),
        "table_number": row.get("table_number"),
        "row_number": row.get("row_number"),
        "source_sequence": row.get("row_index", row.get("source_sequence")),
        "raw_cells": row.get("raw_cells", []),
    }
    return _sha256_text(_canonical_json(payload))


def _scope_hash(parse_result: ParseResult) -> str:
    metadata = parse_result.metadata
    payload = {
        "group_key_version": GROUP_KEY_VERSION,
        "source_sha256": parse_result.source_sha256,
        "npsn": metadata.get("npsn"),
        "nama_sekolah": metadata.get("nama_sekolah"),
        "period": metadata.get("period"),
        "tahun": metadata.get("tahun"),
        "sumber_dana": metadata.get("sumber_dana"),
    }
    return _sha256_text(_canonical_json(payload))[:12]


def _sequence_token(value: Any) -> str:
    if isinstance(value, int):
        return f"{value:06d}"
    text = _ws(value)
    if text.isdigit():
        return f"{int(text):06d}"
    return _sha256_text(text)[:12]


def _looks_like_tax_line(description: str | None) -> bool:
    text = _ws(description)
    if not text:
        return False
    if PAJAK_START_RE.match(text):
        return True
    return bool(PAJAK_ACTION_RE.match(text))


def _extract_tax_type(description: str | None) -> str | None:
    text = _ws(description)
    if not text:
        return None
    lower = text.lower()
    if "pajak" in lower and "bunga" in lower:
        return "PAJAK_BUNGA"
    match = PPh_RE.search(text)
    if match:
        return f"PPh {match.group(1)}"
    if PPN_RE.search(text):
        return "PPN"
    if PAJAK_TOKEN_RE.search(text):
        return "PAJAK_LAIN"
    return None


def _tax_event_type(
    entry_type: str,
    description: str | None,
    amount_in: int | None,
    amount_out: int | None,
) -> str | None:
    if entry_type not in {"PAJAK", "PAJAK_BUNGA"}:
        return None
    if entry_type == "PAJAK_BUNGA":
        return "INTEREST"
    text = _ws(description).lower()
    if re.search(r"\b(koreksi|pembetulan)\b", text):
        return "CORRECTION"
    if re.search(r"\b(disetor|setor|setoran)\b", text):
        return "SETTLED"
    if re.search(r"\b(terima|diterima|dipotong|dipungut)\b", text):
        return "RECEIVED"
    if isinstance(amount_out, int) and amount_out != 0 and not amount_in:
        return "SETTLED"
    if isinstance(amount_in, int) and amount_in != 0 and not amount_out:
        return "RECEIVED"
    return "WITHHELD"


def _classify_row(
    row: dict[str, Any],
    tax_type_code: str | None,
) -> tuple[str, str, list[str]]:
    description = _ws(row.get("uraian"))
    amount_in = row.get("amount_in_rp")
    amount_out = row.get("amount_out_rp")
    positive_in = isinstance(amount_in, int) and amount_in > 0
    positive_out = isinstance(amount_out, int) and amount_out > 0
    has_negative = (
        isinstance(amount_in, int) and amount_in < 0
    ) or (
        isinstance(amount_out, int) and amount_out < 0
    )
    receipt = _ws(row.get("bukti"))
    account = _ws(row.get("rekening"))

    if OPENING_BALANCE_RE.search(description):
        return "SALDO_AWAL", "opening_balance", []
    if MUTASI_RE.search(description):
        return "MUTASI_KAS", "cash_bank_mutation", []
    if tax_type_code == "PAJAK_BUNGA":
        return "PAJAK_BUNGA", "tax_interest_keyword", []
    if tax_type_code is not None:
        return "PAJAK", "tax_keyword", []
    if BUNGA_RE.search(description):
        return "BUNGA", "interest_keyword", []

    reasons: list[str] = []
    if KOREKSI_RE.search(description):
        reasons.append("correction_keyword")
    if has_negative:
        reasons.append("negative_amount")
    if reasons:
        return "KOREKSI", "+".join(reasons), []

    if positive_in and positive_out:
        return "LAINNYA", "dual_side", ["BR-TRX-004"]
    if PENERIMAAN_RE.search(description) or (positive_in and not positive_out):
        return "PENERIMAAN", "income_keyword_or_side", []
    if (
        BELANJA_RE.search(description)
        or (positive_out and not positive_in)
        or BPU_RECEIPT_RE.match(receipt)
        or (account and not positive_in and not positive_out)
    ):
        return "BELANJA", "expense_keyword_or_side", []
    return "LAINNYA", "unclassified", ["BR-TRX-001"]


def _account_code_status(code: str | None) -> tuple[str, bool]:
    text = _ws(code)
    if not text:
        return "MISSING", False
    if ACCOUNT_CODE_RE.match(text):
        return "PRESENT", True
    return "UNKNOWN_FORMAT", False


def _is_visual_continuation(row: dict[str, Any]) -> bool:
    if row.get("parse_status") != "AMBIGUOUS":
        return False
    if _ws(row.get("bukti")):
        return False
    if row.get("date") is not None or row.get("date_raw"):
        return False
    return all(
        row.get(field) is None
        for field in ("amount_in_rp", "amount_out_rp", "saldo_rp")
    )


def _tax_amount(event: dict[str, Any]) -> int:
    amount_in = event.get("amount_in_rp")
    amount_out = event.get("amount_out_rp")
    if isinstance(amount_in, int) and amount_in != 0:
        return amount_in
    if isinstance(amount_out, int) and amount_out != 0:
        return amount_out
    return 0


def normalize_bku(
    parse_result: ParseResult,
    config: dict[str, Any] | None = None,
) -> NormalizedDataset:
    resolved_config = config if config is not None else load_config()
    rules_hash_value = compute_rules_hash(resolved_config)
    source_sha256 = parse_result.source_sha256
    metadata = parse_result.metadata
    period = metadata.get("period")
    scope_hash = _scope_hash(parse_result)

    detail_rows: list[dict[str, Any]] = []
    master_by_key: dict[str, dict[str, Any]] = {}
    account_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    tax_controls: list[dict[str, Any]] = []
    row_links: list[dict[str, Any]] = []
    warnings: list[Finding] = []

    group_line_counts: dict[str, int] = {}
    last_detail_by_group: dict[str, dict[str, Any]] = {}
    previous_detail: dict[str, Any] | None = None
    last_group_key: str | None = None

    for ordinal, row in enumerate(parse_result.raw_rows, start=1):
        source_sequence = row.get("row_index", row.get("source_sequence", ordinal))
        source_ref = _source_ref(row, source_sha256)
        fingerprint = _row_fingerprint(row, source_sha256)
        raw_description = _ws(row.get("uraian"))
        raw_receipt = _ws(row.get("bukti")) or None
        raw_account = _ws(row.get("rekening")) or None
        raw_activity = _ws(row.get("kegiatan")) or None
        raw_date = row.get("date")
        inherited_fields: list[str] = []
        explicit_reasons: list[str] = []

        is_continuation = (
            _is_visual_continuation(row)
            and previous_detail is not None
            and last_group_key is not None
        )
        if is_continuation:
            assert previous_detail is not None and last_group_key is not None
            group_key = last_group_key
            transaction_date = previous_detail.get("transaction_date")
            if transaction_date and not raw_date:
                inherited_fields.append("transaction_date")
                date_source = "FORWARD_FILLED"
            else:
                date_source = "SOURCE" if raw_date else None
            entry_type = previous_detail["entry_type"]
            classification_reason = "continuation"
            tax_type_code = previous_detail.get("tax_type_code")
            account_code = raw_account
            if account_code is None and previous_detail.get("account_code"):
                account_code = previous_detail["account_code"]
                inherited_fields.append("account_code")
            activity_code = raw_activity
            if activity_code is None and previous_detail.get("activity_code"):
                activity_code = previous_detail["activity_code"]
                inherited_fields.append("activity_code")
            receipt_for_group = master_by_key[group_key].get("receipt_number")
        else:
            tax_type_code = (
                _extract_tax_type(raw_description)
                if _looks_like_tax_line(raw_description)
                else None
            )
            entry_type, classification_reason, explicit_reasons = _classify_row(
                row, tax_type_code
            )

            if raw_receipt is not None:
                group_key = f"BUKTI:{scope_hash}:{raw_receipt}"
                receipt_for_group = raw_receipt
            else:
                group_key = (
                    f"NON-BUKTI:{scope_hash}:"
                    f"{_sequence_token(source_sequence)}:{entry_type}"
                )
                receipt_for_group = None

            last_detail = last_detail_by_group.get(group_key)
            transaction_date = raw_date
            date_source = "SOURCE" if transaction_date else None
            if transaction_date is None and last_detail is not None:
                inherited_date = last_detail.get("transaction_date")
                if inherited_date:
                    transaction_date = inherited_date
                    date_source = "FORWARD_FILLED"
                    inherited_fields.append("transaction_date")

            account_code = raw_account
            if (
                account_code is None
                and last_detail is not None
                and last_detail.get("account_code")
            ):
                account_code = last_detail["account_code"]
                inherited_fields.append("account_code")
            activity_code = raw_activity
            if (
                activity_code is None
                and last_detail is not None
                and last_detail.get("activity_code")
            ):
                activity_code = last_detail["activity_code"]
                inherited_fields.append("activity_code")

        amount_in = row.get("amount_in_rp")
        amount_out = row.get("amount_out_rp")
        dual_side = (
            isinstance(amount_in, int)
            and amount_in > 0
            and isinstance(amount_out, int)
            and amount_out > 0
        )
        if dual_side and "BR-TRX-004" not in explicit_reasons:
            explicit_reasons = [*explicit_reasons, "BR-TRX-004"]

        line_sequence = group_line_counts.get(group_key, 0) + 1
        group_line_counts[group_key] = line_sequence
        line_key = f"{group_key}:L{line_sequence:04d}"
        account_status, account_valid = _account_code_status(account_code)
        row_needs_review = (
            row.get("parse_status") != "PARSED"
            or dual_side
            or entry_type == "LAINNYA"
            or (entry_type == "BELANJA" and not account_valid)
            or bool(explicit_reasons)
        )

        if group_key not in master_by_key:
            legacy_id = row.get("legacy_id_grup")
            if legacy_id is None:
                legacy_id = row.get("id_grup")
            master_by_key[group_key] = {
                "id_grup": group_key,
                "group_key": group_key,
                "legacy_id_grup": legacy_id,
                "group_key_version": GROUP_KEY_VERSION,
                "receipt_number": receipt_for_group,
                "receipt_number_raw": receipt_for_group,
                "group_date": transaction_date,
                "category": None,
                "report_block": None,
                "description_main": raw_description or None,
                "group_status": "ACTIVE",
                "entry_types": [],
                "line_count": 0,
                "financial_line_count": 0,
                "line_keys": [],
                "source_sequences": [],
                "amount_in_rp": 0,
                "amount_out_rp": 0,
                "net_amount_rp": 0,
                "known_amount_lines": 0,
                "unknown_amount_lines": 0,
                "has_dual_side": False,
                "needs_review": False,
                "is_bukti_group": receipt_for_group is not None,
            }

        detail = {
            "detail_key": line_key,
            "line_key": line_key,
            "group_key": group_key,
            "id_grup": group_key,
            "line_sequence": line_sequence,
            "source_sequence": source_sequence,
            "row_index": source_sequence,
            "parse_row_id": None,
            "transaction_date": transaction_date,
            "date": transaction_date,
            "date_raw": row.get("date_raw"),
            "date_source": date_source,
            "receipt_number_raw": raw_receipt,
            "receipt_number": raw_receipt,
            "entry_type": entry_type,
            "classification_reason": classification_reason,
            "tax_type_code": tax_type_code,
            "tax_event_type": _tax_event_type(
                entry_type, raw_description, amount_in, amount_out
            ),
            "activity_code": activity_code,
            "activity_code_raw": raw_activity,
            "account_code": account_code,
            "account_code_raw": raw_account,
            "account_code_status": account_status,
            "description": raw_description or None,
            "amount_in_rp": amount_in,
            "amount_out_rp": amount_out,
            "amount_in_raw": row.get("amount_in_raw"),
            "amount_out_raw": row.get("amount_out_raw"),
            "balance_source_rp": row.get("saldo_rp"),
            "balance_source_raw": row.get("saldo_raw"),
            "is_continuation": 1 if is_continuation else 0,
            "parse_status": row.get("parse_status"),
            "inherited_fields": inherited_fields,
            "row_fingerprint": fingerprint,
            "fingerprint_version": FINGERPRINT_VERSION,
            "raw_excerpt": (row.get("raw_text") or "")[:500],
            "source_ref": source_ref,
            "needs_review": row_needs_review,
        }
        detail_rows.append(detail)

        master = master_by_key[group_key]
        if detail["description"] and not master["description_main"]:
            master["description_main"] = detail["description"]
        if master["group_date"] is None and transaction_date:
            master["group_date"] = transaction_date
        if entry_type not in master["entry_types"]:
            master["entry_types"].append(entry_type)
        master["line_count"] += 1
        master["line_keys"].append(line_key)
        master["source_sequences"].append(source_sequence)
        if not is_continuation:
            master["financial_line_count"] += 1
            if isinstance(amount_in, int):
                master["amount_in_rp"] += amount_in
            if isinstance(amount_out, int):
                master["amount_out_rp"] += amount_out
            if amount_in is None or amount_out is None:
                master["unknown_amount_lines"] += 1
            else:
                master["known_amount_lines"] += 1
        master["net_amount_rp"] = master["amount_in_rp"] - master["amount_out_rp"]
        master["has_dual_side"] = master["has_dual_side"] or dual_side
        master["needs_review"] = master["needs_review"] or row_needs_review

        entity_ref = {
            "group_key": group_key,
            "line_key": line_key,
            "source_sequence": source_sequence,
        }
        for code in explicit_reasons:
            if code == "BR-TRX-004":
                warnings.append(
                    _finding(
                        "BR-TRX-004",
                        "Baris memiliki penerimaan dan pengeluaran lebih dari nol; kedua sisi dipertahankan",
                        severity=Severity.WARNING,
                        source_ref=source_ref,
                        rules_hash=rules_hash_value,
                        entity_ref=entity_ref,
                        observed_value={
                            "amount_in_rp": amount_in,
                            "amount_out_rp": amount_out,
                        },
                    )
                )
            elif code == "BR-TRX-001":
                warnings.append(
                    _finding(
                        "BR-TRX-001",
                        "Jenis entri tidak dapat ditentukan dari aturan klasifikasi; ditandai LAINNYA",
                        severity=Severity.WARNING,
                        source_ref=source_ref,
                        rules_hash=rules_hash_value,
                        entity_ref=entity_ref,
                        observed_value=raw_description or None,
                    )
                )

        if (entry_type == "BELANJA" and not account_valid) or (
            raw_account is not None and not account_valid
        ):
            warnings.append(
                _finding(
                    "BR-TRX-012",
                    "Kode rekening kosong atau formatnya tidak dikenal; kode asli dipertahankan",
                    severity=Severity.WARNING,
                    source_ref=source_ref,
                    rules_hash=rules_hash_value,
                    entity_ref=entity_ref,
                    observed_value=account_code,
                    expected_value="format kode rekening profil ARKAS (daftar resmi TBD)",
                )
            )

        if not (
            is_continuation
            and amount_in is None
            and amount_out is None
            and account_code is None
        ):
            account_key_tuple = (
                group_key,
                account_code or "",
                activity_code or "",
            )
            if account_key_tuple not in account_by_key:
                account_rows_key = (
                    f"{group_key}:ACC:"
                    f"{_sha256_text(account_code or 'TANPA_REKENING')[:8]}:"
                    f"{_sha256_text(activity_code or 'TANPA_KEGIATAN')[:8]}"
                )
                account_by_key[account_key_tuple] = {
                    "account_key": account_rows_key,
                    "group_key": group_key,
                    "id_grup": group_key,
                    "account_code": account_code,
                    "activity_code": activity_code,
                    "allocated_amount_rp": 0,
                    "amount_in_rp": 0,
                    "amount_out_rp": 0,
                    "line_keys": [],
                    "line_sequences": [],
                    "source_sequences": [],
                    "code_status": account_status,
                    "allocation_note": (
                        "TANPA_KODE_REKENING"
                        if account_status == "MISSING"
                        else "FORMAT_REKENING_TIDAK_DIKENAL"
                        if account_status == "UNKNOWN_FORMAT"
                        else None
                    ),
                }
            account_row = account_by_key[account_key_tuple]
            account_row["line_keys"].append(line_key)
            account_row["line_sequences"].append(line_sequence)
            account_row["source_sequences"].append(source_sequence)
            if isinstance(amount_in, int):
                account_row["amount_in_rp"] += amount_in
            if isinstance(amount_out, int):
                account_row["amount_out_rp"] += amount_out

        if (
            not is_continuation
            and (entry_type in {"PAJAK", "PAJAK_BUNGA"})
            and detail["tax_event_type"] is not None
        ):
            tax_controls.append(
                {
                    "tax_control_key": f"TAX:{scope_hash}:{_sequence_token(source_sequence)}",
                    "tax_key": (
                        f"{entry_type}:{tax_type_code or '-'}:{source_sequence}"
                    ),
                    "id_grup": group_key,
                    "group_key": group_key,
                    "line_key": line_key,
                    "source_sequence": source_sequence,
                    "transaction_date": transaction_date,
                    "period": period,
                    "event_period": (
                        transaction_date[:7] if transaction_date else None
                    ),
                    "tax_type_code": tax_type_code,
                    "event_type": detail["tax_event_type"],
                    "amount_rp": 0,
                    "amount_in_rp": amount_in,
                    "amount_out_rp": amount_out,
                    "description": raw_description or None,
                    "pair_key": None,
                    "pair_status": "UNPAIRED",
                    "paired_source_sequences": [],
                    "difference_rp": None,
                    "pairing_policy": "TBD",
                    "review_required": True,
                }
            )
            tax_controls[-1]["amount_rp"] = _tax_amount(tax_controls[-1])

        row_links.append(
            {
                "source_sequence": source_sequence,
                "row_index": source_sequence,
                "source_ref": source_ref,
                "row_fingerprint": fingerprint,
                "fingerprint_version": FINGERPRINT_VERSION,
                "group_key": group_key,
                "id_grup": group_key,
                "line_key": line_key,
                "detail_key": line_key,
                "line_sequence": line_sequence,
                "parse_status": row.get("parse_status"),
                "is_continuation": 1 if is_continuation else 0,
                "entry_type": entry_type,
                "inherited_fields": inherited_fields,
                "source_fields": {
                    "date_raw": row.get("date_raw"),
                    "bukti": raw_receipt,
                    "rekening": raw_account,
                    "kegiatan": raw_activity,
                    "uraian": raw_description or None,
                    "amount_in_raw": row.get("amount_in_raw"),
                    "amount_out_raw": row.get("amount_out_raw"),
                    "saldo_raw": row.get("saldo_raw"),
                },
            }
        )

        previous_detail = detail
        last_group_key = group_key
        last_detail_by_group[group_key] = detail

    master_groups: list[dict[str, Any]] = []
    for master in master_by_key.values():
        entry_types = master["entry_types"]
        if entry_types == ["BELANJA"]:
            if master["receipt_number"] and BPU_RECEIPT_RE.match(
                master["receipt_number"]
            ):
                master["category"] = "BELANJA_BPU"
            else:
                master["category"] = "BELANJA"
        elif len(entry_types) == 1:
            master["category"] = entry_types[0]
        else:
            master["category"] = "MIXED"
        master["group_status"] = "REVIEW" if master["needs_review"] else "ACTIVE"
        master_groups.append(master)

    account_rows: list[dict[str, Any]] = []
    for account_row in account_by_key.values():
        if account_row["amount_out_rp"] != 0:
            account_row["allocated_amount_rp"] = account_row["amount_out_rp"]
        else:
            account_row["allocated_amount_rp"] = account_row["amount_in_rp"]
        account_rows.append(account_row)

    return NormalizedDataset(
        detail_rows=detail_rows,
        master_groups=master_groups,
        account_rows=account_rows,
        tax_controls=tax_controls,
        row_links=row_links,
        normalization_warnings=warnings,
        metric_definitions_version=METRIC_DEFINITIONS_VERSION,
    )


normalize = normalize_bku
