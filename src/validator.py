from __future__ import annotations

import re
from typing import Any

from src.config_loader import load_config, rules_hash as compute_rules_hash
from src.contracts import Finding, NormalizedDataset, ParseResult, ValidationResult
from src.normalizer_bku import METRIC_DEFINITIONS_VERSION
from src.schemas import FindingStage, Severity, ValidationStatus

VALIDATOR_VERSION = "0.1.0-baseline"

RECEIPT_SERIES_RE = re.compile(r"^([A-Za-z]+)(\d+)$")


def _money(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _num(value: Any) -> int:
    return _money(value) or 0


def _finding(
    code: str,
    message: str,
    *,
    severity: Severity,
    rules_hash: str,
    source_ref: dict[str, Any] | None = None,
    entity_ref: dict[str, Any] | None = None,
    observed_value: Any = None,
    expected_value: Any = None,
    difference_value: int | None = None,
) -> Finding:
    return Finding(
        code=code,
        severity=severity,
        message=message,
        stage=FindingStage.VALIDATOR,
        source_ref=source_ref,
        entity_ref=entity_ref,
        observed_value=observed_value,
        expected_value=expected_value,
        difference_value=difference_value,
        rules_hash=rules_hash,
    )


def _previous_month(period: str) -> str | None:
    match = re.fullmatch(r"(\d{4})-(\d{2})", period or "")
    if not match:
        return None
    year = int(match.group(1))
    month = int(match.group(2))
    month -= 1
    if month == 0:
        month = 12
        year -= 1
    return f"{year:04d}-{month:02d}"


def _scope(metadata: dict[str, Any], source_sha256: str) -> dict[str, Any]:
    return {
        "source_sha256": source_sha256,
        "npsn": metadata.get("npsn"),
        "nama_sekolah": metadata.get("nama_sekolah"),
        "tahun": metadata.get("tahun"),
        "period": metadata.get("period"),
        "sumber_dana": metadata.get("sumber_dana"),
    }


def validate_bku(
    parse_result: ParseResult,
    normalized: NormalizedDataset,
    config: dict[str, Any] | None = None,
    *,
    previous_period: dict[str, Any] | None = None,
) -> ValidationResult:
    resolved_config = config if config is not None else load_config()
    rules_hash_value = compute_rules_hash(resolved_config)
    tolerance = int(resolved_config.get("validation", {}).get("tolerance_rp", 0))
    configured_blocking = {
        str(code)
        for code in resolved_config.get("validation", {}).get("blocking_codes", [])
    }

    source_sha256 = parse_result.source_sha256
    metadata = parse_result.metadata
    period = metadata.get("period")
    details = list(normalized.detail_rows)
    groups = list(normalized.master_groups)
    accounts = list(normalized.account_rows)
    tax_controls = list(normalized.tax_controls)
    row_links = list(normalized.row_links)

    findings: list[Finding] = [
        *parse_result.parse_warnings,
        *normalized.normalization_warnings,
    ]

    def add(
        code: str,
        message: str,
        *,
        severity: Severity,
        source_ref: dict[str, Any] | None = None,
        entity_ref: dict[str, Any] | None = None,
        observed_value: Any = None,
        expected_value: Any = None,
        difference_value: int | None = None,
    ) -> None:
        findings.append(
            _finding(
                code,
                message,
                severity=severity,
                rules_hash=rules_hash_value,
                source_ref=source_ref,
                entity_ref=entity_ref,
                observed_value=observed_value,
                expected_value=expected_value,
                difference_value=difference_value,
            )
        )

    group_by_key = {group["group_key"]: group for group in groups}
    detail_by_key = {detail["detail_key"]: detail for detail in details}

    seen_sequences: set[Any] = set()
    seen_line_keys: set[str] = set()
    for detail in details:
        sequence = detail.get("source_sequence")
        source_ref = detail.get("source_ref") or {"source_sha256": source_sha256}
        entity_ref = {
            "group_key": detail.get("group_key"),
            "line_key": detail.get("line_key"),
            "source_sequence": sequence,
        }

        if sequence in seen_sequences:
            add(
                "BR-TRX-008",
                "source_sequence tidak unik dalam satu hasil normalisasi",
                severity=Severity.ERROR,
                source_ref=source_ref,
                entity_ref=entity_ref,
                observed_value=sequence,
            )
        seen_sequences.add(sequence)

        line_key = detail.get("line_key")
        if line_key in seen_line_keys:
            add(
                "BR-TRX-008",
                "line_key tidak unik dalam satu grup",
                severity=Severity.ERROR,
                source_ref=source_ref,
                entity_ref=entity_ref,
                observed_value=line_key,
            )
        seen_line_keys.add(line_key)

        group_key = detail.get("group_key")
        group = group_by_key.get(group_key)
        if group is None:
            add(
                "BR-TRX-007",
                "Baris detail tidak memiliki master group yang sah",
                severity=Severity.ERROR,
                source_ref=source_ref,
                entity_ref=entity_ref,
                observed_value=group_key,
            )
        elif line_key not in group.get("line_keys", []):
            add(
                "BR-TRX-007",
                "Baris detail tidak tercatat pada line_keys master group",
                severity=Severity.ERROR,
                source_ref=source_ref,
                entity_ref=entity_ref,
                observed_value=line_key,
                expected_value=group.get("line_keys"),
            )

    for link in row_links:
        if link.get("line_key") not in detail_by_key:
            add(
                "BR-TRX-007",
                "row_links mengarah ke detail yang tidak ada",
                severity=Severity.ERROR,
                source_ref=link.get("source_ref"),
                entity_ref={"line_key": link.get("line_key")},
                observed_value=link.get("line_key"),
            )

    for group in groups:
        group_details = [
            detail
            for detail in details
            if detail.get("group_key") == group.get("group_key")
        ]
        if len(group_details) != group.get("line_count"):
            add(
                "BR-TRX-006",
                "Jumlah detail grup tidak sama dengan line_count master",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256, "group_key": group.get("group_key")},
                entity_ref={"group_key": group.get("group_key")},
                observed_value=len(group_details),
                expected_value=group.get("line_count"),
            )

        financial_details = [
            detail for detail in group_details if not detail.get("is_continuation")
        ]
        calculated_in = sum(_num(detail.get("amount_in_rp")) for detail in financial_details)
        calculated_out = sum(_num(detail.get("amount_out_rp")) for detail in financial_details)
        if calculated_in != _num(group.get("amount_in_rp")) or calculated_out != _num(
            group.get("amount_out_rp")
        ):
            add(
                "BR-REC-003",
                "Akumulasi nominal grup tidak cocok dengan detail; berisiko double count",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256, "group_key": group.get("group_key")},
                entity_ref={"group_key": group.get("group_key")},
                observed_value={
                    "detail_in_rp": calculated_in,
                    "detail_out_rp": calculated_out,
                    "master_in_rp": group.get("amount_in_rp"),
                    "master_out_rp": group.get("amount_out_rp"),
                },
            )

    account_in = sum(_num(account.get("amount_in_rp")) for account in accounts)
    account_out = sum(_num(account.get("amount_out_rp")) for account in accounts)
    detail_in = sum(_num(detail.get("amount_in_rp")) for detail in details)
    detail_out = sum(_num(detail.get("amount_out_rp")) for detail in details)
    if account_in != detail_in or account_out != detail_out:
        add(
            "BR-REC-003",
            "Akumulasi account_rows tidak sama dengan detail_rows",
            severity=Severity.ERROR,
            source_ref={"source_sha256": source_sha256},
            observed_value={
                "account_in_rp": account_in,
                "detail_in_rp": detail_in,
                "account_out_rp": account_out,
                "detail_out_rp": detail_out,
            },
        )

    opening_rows = [detail for detail in details if detail.get("entry_type") == "SALDO_AWAL"]
    opening_in = sum(_num(detail.get("amount_in_rp")) for detail in opening_rows)
    opening_out = sum(_num(detail.get("amount_out_rp")) for detail in opening_rows)
    opening_amount_net = opening_in - opening_out
    opening_balance_sum = sum(
        _num(detail.get("balance_source_rp")) for detail in opening_rows
    )
    if opening_amount_net != 0:
        saldo_awal_total = opening_amount_net
        opening_basis = "AMOUNT_COLUMN_NET"
    else:
        saldo_awal_total = opening_balance_sum
        opening_basis = "BALANCE_COLUMN_SUM"

    entry_in: dict[str, int] = {}
    entry_out: dict[str, int] = {}
    for detail in details:
        entry_type = str(detail.get("entry_type") or "LAINNYA")
        if entry_type == "SALDO_AWAL":
            continue
        entry_in[entry_type] = entry_in.get(entry_type, 0) + _num(detail.get("amount_in_rp"))
        entry_out[entry_type] = entry_out.get(entry_type, 0) + _num(detail.get("amount_out_rp"))

    def type_in(entry_type: str) -> int:
        return entry_in.get(entry_type, 0)

    def type_out(entry_type: str) -> int:
        return entry_out.get(entry_type, 0)

    total_penerimaan = detail_in
    total_pengeluaran = detail_out
    penerimaan_transaksi = sum(entry_in.values())
    pengeluaran_transaksi = sum(entry_out.values())
    penerimaan_murni = type_in("PENERIMAAN")
    belanja_murni = type_out("BELANJA")
    mutasi_penerimaan = type_in("MUTASI_KAS")
    mutasi_pengeluaran = type_out("MUTASI_KAS")
    pajak_terima = type_in("PAJAK")
    pajak_setor = type_out("PAJAK")
    pajak_bunga_masuk = type_in("PAJAK_BUNGA")
    pajak_bunga_keluar = type_out("PAJAK_BUNGA")
    bunga_bank = type_in("BUNGA")
    koreksi_masuk = type_in("KOREKSI")
    koreksi_keluar = type_out("KOREKSI")
    lainnya_masuk = type_in("LAINNYA")
    lainnya_keluar = type_out("LAINNYA")

    bpu_group_keys = {
        group["group_key"]
        for group in groups
        if group.get("category") == "BELANJA_BPU"
    }
    belanja_bpu_murni = sum(
        _num(detail.get("amount_out_rp"))
        for detail in details
        if detail.get("group_key") in bpu_group_keys
    )

    pajak_terima_total = sum(
        _num(tax.get("amount_rp"))
        for tax in tax_controls
        if tax.get("event_type") == "RECEIVED"
    )
    pajak_setor_total = sum(
        _num(tax.get("amount_rp"))
        for tax in tax_controls
        if tax.get("event_type") == "SETTLED"
    )

    unknown_amount_lines = sum(
        1
        for detail in details
        if not detail.get("is_continuation")
        and (
            not isinstance(detail.get("amount_in_rp"), int)
            or not isinstance(detail.get("amount_out_rp"), int)
        )
    )

    footer = parse_result.expected_totals or {}
    footer_in = _money(footer.get("total_in"))
    footer_out = _money(footer.get("total_out"))
    footer_closing = _money(footer.get("saldo_akhir"))
    metadata_closing = _money(metadata.get("saldo_buku_akhir"))

    last_balance = None
    for detail in details:
        balance = _money(detail.get("balance_source_rp"))
        if balance is not None and not detail.get("is_continuation"):
            last_balance = balance
    source_closing = (
        footer_closing
        if footer_closing is not None
        else metadata_closing
        if metadata_closing is not None
        else last_balance
    )

    running_balance = saldo_awal_total
    balance_checked_rows = 0
    balance_mismatch_count = 0
    for detail in details:
        if detail.get("entry_type") == "SALDO_AWAL":
            continue
        amount_in = _money(detail.get("amount_in_rp"))
        amount_out = _money(detail.get("amount_out_rp"))
        if amount_in is not None:
            running_balance += amount_in
        if amount_out is not None:
            running_balance -= amount_out

        source_balance = _money(detail.get("balance_source_rp"))
        if source_balance is None:
            continue
        balance_checked_rows += 1
        difference = source_balance - running_balance
        if abs(difference) > tolerance:
            balance_mismatch_count += 1
            add(
                "BR-BAL-001",
                "Saldo berjalan sumber tidak sama dengan saldo hitung",
                severity=Severity.ERROR,
                source_ref=detail.get("source_ref"),
                entity_ref={
                    "group_key": detail.get("group_key"),
                    "line_key": detail.get("line_key"),
                    "source_sequence": detail.get("source_sequence"),
                },
                observed_value={
                    "saldo_sumber_rp": source_balance,
                    "saldo_hitung_rp": running_balance,
                    "amount_in_rp": amount_in,
                    "amount_out_rp": amount_out,
                },
                expected_value={"selisih_maksimal_rp": tolerance},
                difference_value=difference,
            )

    computed_closing = running_balance
    saldo_akhir = source_closing if source_closing is not None else computed_closing
    closing_difference = (
        source_closing - computed_closing if source_closing is not None else None
    )

    if source_closing is None:
        add(
            "BR-BAL-003",
            "Tidak ada saldo akhir sumber yang dapat dipercaya",
            severity=Severity.ERROR,
            source_ref={"source_sha256": source_sha256},
            observed_value={"last_balance_rp": last_balance},
        )
    elif closing_difference is not None and abs(closing_difference) > tolerance:
        add(
            "BR-BAL-006",
            "Saldo akhir footer/sumber tidak sama dengan saldo hasil perhitungan",
            severity=Severity.ERROR,
            source_ref={"source_sha256": source_sha256},
            observed_value={
                "saldo_akhir_sumber_rp": source_closing,
                "saldo_akhir_hitung_rp": computed_closing,
            },
            expected_value={"selisih_maksimal_rp": tolerance},
            difference_value=closing_difference,
        )

    missing_footer_fields = [
        name
        for name, value in (
            ("total_in", footer_in),
            ("total_out", footer_out),
            ("saldo_akhir", footer_closing),
        )
        if value is None
    ]
    if missing_footer_fields:
        add(
            "BR-BAL-007",
            "Sebagian atau seluruh nilai footer Jumlah tidak tersedia; pemeriksaan footer tidak lengkap",
            severity=Severity.WARNING,
            source_ref={"source_sha256": source_sha256},
            observed_value={"missing_fields": missing_footer_fields},
        )
    else:
        footer_in_difference = total_penerimaan - footer_in
        if abs(footer_in_difference) > tolerance:
            add(
                "BR-BAL-004",
                "Total penerimaan hasil agregasi tidak sama dengan footer sumber",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256},
                observed_value={
                    "total_penerimaan_hitung_rp": total_penerimaan,
                    "total_penerimaan_footer_rp": footer_in,
                },
                difference_value=footer_in_difference,
            )
        footer_out_difference = total_pengeluaran - footer_out
        if abs(footer_out_difference) > tolerance:
            add(
                "BR-BAL-005",
                "Total pengeluaran hasil agregasi tidak sama dengan footer sumber",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256},
                observed_value={
                    "total_pengeluaran_hitung_rp": total_pengeluaran,
                    "total_pengeluaran_footer_rp": footer_out,
                },
                difference_value=footer_out_difference,
            )

    in_components = {
        "saldo_awal_kolom": opening_in,
        "penerimaan_murni": penerimaan_murni,
        "mutasi_penerimaan": mutasi_penerimaan,
        "pajak_terima": pajak_terima,
        "pajak_bunga_penerimaan": pajak_bunga_masuk,
        "bunga_bank": bunga_bank,
        "koreksi_masuk": koreksi_masuk,
        "lainnya_masuk": lainnya_masuk,
        "belanja_sisi_penerimaan": type_in("BELANJA"),
    }
    out_components = {
        "saldo_awal_kolom": opening_out,
        "belanja_murni": belanja_murni,
        "mutasi_pengeluaran": mutasi_pengeluaran,
        "pajak_setor": pajak_setor,
        "pajak_bunga_pengeluaran": pajak_bunga_keluar,
        "bunga_sisi_pengeluaran": type_out("BUNGA"),
        "koreksi_keluar": koreksi_keluar,
        "lainnya_keluar": lainnya_keluar,
        "penerimaan_sisi_pengeluaran": type_out("PENERIMAAN"),
    }
    reconciled_in = sum(in_components.values())
    reconciled_out = sum(out_components.values())
    internal_difference_in = total_penerimaan - reconciled_in
    internal_difference_out = total_pengeluaran - reconciled_out
    if internal_difference_in != 0 or internal_difference_out != 0:
        add(
            "BR-REC-003",
            "Komponen rekonsiliasi tidak mempartisi seluruh baris secara unik",
            severity=Severity.ERROR,
            source_ref={"source_sha256": source_sha256},
            observed_value={
                "difference_in_rp": internal_difference_in,
                "difference_out_rp": internal_difference_out,
            },
        )

    reconciliation_difference_in = (
        footer_in - reconciled_in if footer_in is not None else internal_difference_in
    )
    reconciliation_difference_out = (
        footer_out - reconciled_out if footer_out is not None else internal_difference_out
    )
    if footer_in is not None and abs(reconciliation_difference_in) > tolerance:
        add(
            "BR-REC-001",
            "Komponen sisi masuk tidak merekonsiliasi total pembanding sumber",
            severity=Severity.ERROR,
            source_ref={"source_sha256": source_sha256},
            observed_value={
                "components_rp": in_components,
                "footer_total_in_rp": footer_in,
            },
            difference_value=reconciliation_difference_in,
        )
    if footer_out is not None and abs(reconciliation_difference_out) > tolerance:
        add(
            "BR-REC-002",
            "Komponen sisi keluar tidak merekonsiliasi total pembanding sumber",
            severity=Severity.ERROR,
            source_ref={"source_sha256": source_sha256},
            observed_value={
                "components_rp": out_components,
                "footer_total_out_rp": footer_out,
            },
            difference_value=reconciliation_difference_out,
        )

    for detail in details:
        source_ref = detail.get("source_ref")
        entity_ref = {
            "group_key": detail.get("group_key"),
            "line_key": detail.get("line_key"),
            "source_sequence": detail.get("source_sequence"),
        }
        transaction_date = detail.get("transaction_date")
        if not transaction_date:
            if detail.get("entry_type") != "SALDO_AWAL" and not detail.get("is_continuation"):
                add(
                    "BR-TRX-010",
                    "Tanggal transaksi tidak tersedia",
                    severity=Severity.WARNING,
                    source_ref=source_ref,
                    entity_ref=entity_ref,
                    expected_value=period,
                )
        elif period and str(transaction_date)[:7] != str(period)[:7]:
            add(
                "BR-TRX-010",
                "Tanggal transaksi berada di luar periode validasi",
                severity=Severity.WARNING,
                source_ref=source_ref,
                entity_ref=entity_ref,
                observed_value=transaction_date,
                expected_value=period,
            )

        amount_in = _money(detail.get("amount_in_rp"))
        amount_out = _money(detail.get("amount_out_rp"))
        if (
            detail.get("entry_type") != "SALDO_AWAL"
            and not detail.get("is_continuation")
            and amount_in == 0
            and amount_out == 0
        ):
            add(
                "BR-TRX-005",
                "Baris memiliki nominal nol dan dipertahankan sebagai baris informatif",
                severity=Severity.INFO,
                source_ref=source_ref,
                entity_ref=entity_ref,
            )

        if (
            (amount_in is not None and amount_in < 0)
            or (amount_out is not None and amount_out < 0)
        ) and detail.get("entry_type") != "KOREKSI":
            add(
                "BR-TRX-011",
                "Nominal negatif hanya boleh digunakan pada klasifikasi koreksi eksplisit",
                severity=Severity.ERROR,
                source_ref=source_ref,
                entity_ref=entity_ref,
                observed_value={"amount_in_rp": amount_in, "amount_out_rp": amount_out},
            )

    receipt_groups: dict[str, list[dict[str, Any]]] = {}
    for group in groups:
        receipt = group.get("receipt_number")
        if receipt:
            receipt_groups.setdefault(str(receipt), []).append(group)

    for receipt, receipt_group_list in receipt_groups.items():
        if len(receipt_group_list) > 1:
            add(
                "BR-DUP-005",
                "Satu nomor bukti mengarah ke lebih dari satu master group",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256, "receipt_number": receipt},
                entity_ref={"receipt_number": receipt},
                observed_value=[group.get("group_key") for group in receipt_group_list],
            )

        group = receipt_group_list[0]
        if (
            len(receipt_group_list) == 1
            and _num(group.get("financial_line_count")) > 1
            and group.get("category") not in {"BELANJA", "BELANJA_BPU"}
        ):
            add(
                "BR-DUP-002",
                "Nomor bukti berulang pada beberapa baris finansial di luar pola belanja multi-item BPU",
                severity=Severity.WARNING,
                source_ref={"source_sha256": source_sha256, "receipt_number": receipt},
                entity_ref={
                    "group_key": group.get("group_key"),
                    "receipt_number": receipt,
                },
                observed_value={
                    "receipt_number": receipt,
                    "source_sequences": group.get("source_sequences"),
                    "category": group.get("category"),
                },
            )

    receipt_series: dict[str, set[int]] = {}
    for receipt in receipt_groups:
        match = RECEIPT_SERIES_RE.fullmatch(receipt)
        if not match:
            continue
        prefix, number_text = match.groups()
        receipt_series.setdefault(prefix.upper(), set()).add(int(number_text))
    for prefix, numbers in receipt_series.items():
        missing = [
            number
            for number in range(min(numbers), max(numbers) + 1)
            if number not in numbers
        ]
        if missing:
            add(
                "BR-DUP-003",
                "Terdapat gap numerik pada seri nomor bukti; gap bukan bukti transaksi hilang",
                severity=Severity.INFO,
                source_ref={"source_sha256": source_sha256, "receipt_prefix": prefix},
                entity_ref={"receipt_prefix": prefix},
                observed_value={"missing_numbers": missing},
            )

    tax_line_keys = {detail.get("line_key") for detail in details}
    for tax in tax_controls:
        if tax.get("line_key") not in tax_line_keys or tax.get("group_key") not in group_by_key:
            add(
                "BR-TAX-001",
                "Kontrol pajak mengarah ke baris atau grup yang tidak ada",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256},
                entity_ref={
                    "tax_control_key": tax.get("tax_control_key"),
                    "line_key": tax.get("line_key"),
                    "group_key": tax.get("group_key"),
                },
            )
    if tax_controls:
        add(
            "BR-TAX-002",
            "Pencocokan dan carry-over pajak tidak dijalankan; kebijakan pairing masih TBD",
            severity=Severity.INFO,
            source_ref={"source_sha256": source_sha256},
            observed_value={"tax_control_count": len(tax_controls)},
            expected_value={"pairing_policy": "TBD"},
        )
        if pajak_terima_total != pajak_terima:
            add(
                "BR-TAX-007",
                "Total pajak terima pada tax controls tidak sama dengan detail pajak",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256},
                observed_value={
                    "pajak_terima_total": pajak_terima_total,
                    "pajak_terima": pajak_terima,
                },
                difference_value=pajak_terima_total - pajak_terima,
            )

    bank_closing = _money(metadata.get("saldo_bank"))
    cash_closing = _money(metadata.get("saldo_tunai"))
    bku_closing_metadata = _money(metadata.get("saldo_buku_akhir"))
    cash_status = "NOT_AVAILABLE"
    cash_difference = None
    if bank_closing is not None and cash_closing is not None and bku_closing_metadata is not None:
        cash_status = "PASS"
        cash_difference = bku_closing_metadata - (bank_closing + cash_closing)
        if abs(cash_difference) > tolerance:
            cash_status = "FAIL"
            add(
                "BR-CASH-001",
                "Saldo bank + saldo tunai tidak sama dengan saldo BKU penutupan",
                severity=Severity.ERROR,
                source_ref={"source_sha256": source_sha256},
                observed_value={
                    "saldo_bank_rp": bank_closing,
                    "saldo_tunai_rp": cash_closing,
                    "saldo_bku_rp": bku_closing_metadata,
                },
                difference_value=cash_difference,
            )
    elif (
        (bank_closing is None) != (cash_closing is None)
        or (
            bank_closing is not None
            and cash_closing is not None
            and bku_closing_metadata is None
        )
    ):
        cash_status = "NOT_CHECKED"
        add(
            "BR-CASH-002",
            "Komponen saldo kas/bank tidak lengkap; sub-ledger tidak dapat divalidasi",
            severity=Severity.NOT_CHECKED,
            source_ref={"source_sha256": source_sha256},
            observed_value={
                "saldo_bank_rp": bank_closing,
                "saldo_tunai_rp": cash_closing,
                "saldo_bku_rp": bku_closing_metadata,
            },
        )

    chain_status = "NOT_AVAILABLE"
    chain_difference = None
    if previous_period is not None:
        previous_closing = _money(
            previous_period.get("saldo_akhir", previous_period.get("closing_balance_rp"))
        )
        previous_period_id = previous_period.get("period")
        expected_previous_period = _previous_month(str(period)) if period else None
        context_matches = True
        if previous_period_id and expected_previous_period:
            context_matches = previous_period_id == expected_previous_period
        for key in ("npsn", "sumber_dana", "tahun"):
            previous_value = previous_period.get(key)
            current_value = metadata.get(key)
            if previous_value is not None and current_value is not None:
                context_matches = context_matches and previous_value == current_value

        if previous_closing is None or not context_matches:
            chain_status = "NOT_CHECKED"
            add(
                "BR-CHAIN-002",
                "Histori periode sebelumnya tidak lengkap atau konteksnya tidak cocok",
                severity=Severity.NOT_CHECKED,
                source_ref={"source_sha256": source_sha256},
                observed_value={
                    "previous_period": previous_period_id,
                    "current_period": period,
                    "previous_closing_rp": previous_closing,
                    "expected_previous_period": expected_previous_period,
                },
            )
        else:
            chain_difference = saldo_awal_total - previous_closing
            if abs(chain_difference) > tolerance:
                chain_status = "WARN"
                add(
                    "BR-CHAIN-001",
                    "Saldo awal periode berjalan tidak sama dengan saldo akhir periode sebelumnya",
                    severity=Severity.WARNING,
                    source_ref={"source_sha256": source_sha256},
                    observed_value={
                        "saldo_awal_rp": saldo_awal_total,
                        "saldo_akhir_sebelumnya_rp": previous_closing,
                        "previous_period": previous_period_id,
                        "current_period": period,
                    },
                    difference_value=chain_difference,
                )
            else:
                chain_status = "PASS"

    configured_hits = [finding for finding in findings if finding.code in configured_blocking]
    error_hits = [finding for finding in findings if finding.severity == Severity.ERROR]
    blocking_codes = sorted(
        configured_blocking
        | {finding.code for finding in error_hits}
        | {finding.code for finding in configured_hits}
    )

    if error_hits or configured_hits:
        status = ValidationStatus.FAIL
    elif any(
        finding.severity in (Severity.WARNING, Severity.NOT_CHECKED)
        for finding in findings
    ):
        status = ValidationStatus.WARN
    else:
        status = ValidationStatus.PASS

    warn_final_policy = resolved_config.get("validation", {}).get(
        "warn_final_policy", "TBD"
    )
    warning_codes = sorted(
        {
            finding.code
            for finding in findings
            if finding.severity in (Severity.WARNING, Severity.NOT_CHECKED)
        }
    )
    if status == ValidationStatus.FAIL:
        final_output_gate = {
            "final_output_allowed": False,
            "decision": "BLOCKED_FAIL",
            "blocking_codes": blocking_codes,
            "warn_final_policy": warn_final_policy,
            "note": "FAIL memblokir ekspor/arsip final; keluaran draft diagnostik tetap diizinkan dengan label.",
        }
    elif status == ValidationStatus.WARN:
        final_output_gate = {
            "final_output_allowed": False,
            "decision": "HELD_WARN_POLICY_TBD",
            "warning_codes": warning_codes,
            "warn_final_policy": warn_final_policy,
            "note": "WARN ditahan untuk final/arsip sampai kebijakan kode disetujui.",
        }
    else:
        final_output_gate = {
            "final_output_allowed": True,
            "decision": "PASS_TO_REVIEW",
            "blocking_codes": [],
            "warn_final_policy": warn_final_policy,
            "note": "PASS bukan persetujuan workflow atau jaminan audit.",
        }

    validation_scope = [
        "SOURCE_TRACEABILITY",
        "STRUCTURE",
        "RUNNING_BALANCE",
        "FOOTER_TOTALS",
        "RECONCILIATION_COMPONENTS",
        "DATE_PERIOD",
        "DUPLICATE_AND_GAP",
        "ZERO_AND_NEGATIVE_AMOUNT",
        "TAX_CONTROLS",
        "METRIC_CONSISTENCY",
    ]
    if cash_status != "NOT_AVAILABLE":
        validation_scope.append("CASH_SUBLEDGER")
    if chain_status != "NOT_AVAILABLE":
        validation_scope.append("PREVIOUS_PERIOD_CHAIN")

    summary = {
        "validator_version": VALIDATOR_VERSION,
        "metric_definitions_version": METRIC_DEFINITIONS_VERSION,
        "ruleset_name": resolved_config.get("ruleset", {}).get("name"),
        "ruleset_version": resolved_config.get("ruleset", {}).get("version"),
        "rules_hash": rules_hash_value,
        "scope": _scope(metadata, source_sha256),
        "row_count": len(details),
        "group_count": len(groups),
        "account_row_count": len(accounts),
        "tax_control_count": len(tax_controls),
        "finding_counts": {
            "ERROR": sum(1 for finding in findings if finding.severity == Severity.ERROR),
            "WARNING": sum(1 for finding in findings if finding.severity == Severity.WARNING),
            "INFO": sum(1 for finding in findings if finding.severity == Severity.INFO),
            "NOT_CHECKED": sum(
                1 for finding in findings if finding.severity == Severity.NOT_CHECKED
            ),
        },
        "validation_status": status.value,
        "configured_blocking_codes": sorted(configured_blocking),
        "blocking_codes": blocking_codes,
        "final_output_gate": final_output_gate,
        "tolerance_rp": tolerance,
        "total_penerimaan": total_penerimaan,
        "total_pengeluaran": total_pengeluaran,
        "saldo_awal_total": saldo_awal_total,
        "saldo_awal_basis": opening_basis,
        "saldo_akhir": saldo_akhir,
        "saldo_akhir_sumber_rp": source_closing,
        "saldo_akhir_hitung_rp": computed_closing,
        "penerimaan_murni": penerimaan_murni,
        "penerimaan_transaksi": penerimaan_transaksi,
        "pengeluaran_transaksi": pengeluaran_transaksi,
        "mutasi_penerimaan": mutasi_penerimaan,
        "mutasi_pengeluaran": mutasi_pengeluaran,
        "belanja_murni": belanja_murni,
        "belanja_bpu_murni": belanja_bpu_murni,
        "pajak_terima": pajak_terima,
        "pajak_terima_total": pajak_terima_total,
        "pajak_setor": pajak_setor,
        "pajak_setor_total": pajak_setor_total,
        "bunga_bank": bunga_bank,
        "koreksi_masuk": koreksi_masuk,
        "koreksi_keluar": koreksi_keluar,
        "lainnya_masuk": lainnya_masuk,
        "lainnya_keluar": lainnya_keluar,
        "unknown_amount_lines": unknown_amount_lines,
        "metric_status": "KNOWN" if unknown_amount_lines == 0 else "NOT_AVAILABLE",
        "checks": {
            "running_balance": {
                "status": "PASS" if balance_mismatch_count == 0 else "FAIL",
                "checked_rows": balance_checked_rows,
                "mismatch_count": balance_mismatch_count,
            },
            "footer": {
                "status": "PASS"
                if not missing_footer_fields
                and not any(f.code in {"BR-BAL-004", "BR-BAL-005"} for f in findings)
                else "WARNING"
                if missing_footer_fields
                else "FAIL",
                "missing_fields": missing_footer_fields,
            },
            "cash_subledger": {
                "status": cash_status,
                "difference_rp": cash_difference,
                "saldo_bank_rp": bank_closing,
                "saldo_tunai_rp": cash_closing,
                "saldo_bku_rp": bku_closing_metadata,
            },
            "previous_period_chain": {
                "status": chain_status,
                "difference_rp": chain_difference,
                "previous_period": previous_period.get("period") if previous_period else None,
            },
            "tax_pairing": {
                "status": "NOT_CHECKED" if tax_controls else "NOT_APPLICABLE",
                "policy": "TBD",
            },
        },
    }

    reconciliation_summary = {
        "metric_definitions_version": METRIC_DEFINITIONS_VERSION,
        "rules_hash": rules_hash_value,
        "scope": summary["scope"],
        "total_penerimaan": total_penerimaan,
        "total_pengeluaran": total_pengeluaran,
        "saldo_awal_total": saldo_awal_total,
        "saldo_awal_basis": opening_basis,
        "saldo_akhir": saldo_akhir,
        "saldo_akhir_sumber_rp": source_closing,
        "saldo_akhir_hitung_rp": computed_closing,
        "belanja_bpu_murni": belanja_bpu_murni,
        "penerimaan_murni": penerimaan_murni,
        "penerimaan_transaksi": penerimaan_transaksi,
        "pengeluaran_transaksi": pengeluaran_transaksi,
        "mutasi_penerimaan": mutasi_penerimaan,
        "mutasi_pengeluaran": mutasi_pengeluaran,
        "belanja_murni": belanja_murni,
        "pajak_terima": pajak_terima,
        "pajak_terima_total": pajak_terima_total,
        "pajak_setor": pajak_setor,
        "pajak_setor_total": pajak_setor_total,
        "bunga_bank": bunga_bank,
        "in_components": in_components,
        "out_components": out_components,
        "reconciled_in_rp": reconciled_in,
        "reconciled_out_rp": reconciled_out,
        "difference_in_rp": reconciliation_difference_in,
        "difference_out_rp": reconciliation_difference_out,
        "internal_difference_in_rp": internal_difference_in,
        "internal_difference_out_rp": internal_difference_out,
        "closing_formula_rp": saldo_awal_total
        + penerimaan_transaksi
        - pengeluaran_transaksi,
        "closing_difference_rp": closing_difference,
        "footer": {
            "total_in_rp": footer_in,
            "total_out_rp": footer_out,
            "saldo_akhir_rp": footer_closing,
        },
        "cash_subledger": summary["checks"]["cash_subledger"],
        "previous_period_chain": summary["checks"]["previous_period_chain"],
        "tax_pairing": summary["checks"]["tax_pairing"],
    }

    return ValidationResult(
        status=status,
        findings=findings,
        summary=summary,
        reconciliation_summary=reconciliation_summary,
        blocking_codes=blocking_codes,
        rules_hash=rules_hash_value,
        validation_scope=validation_scope,
    )


validate = validate_bku
