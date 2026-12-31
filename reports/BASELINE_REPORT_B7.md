# Laporan Baseline B7 — Verifikasi Lokal SPJBOS

**Produk:** SPJBOS — Sistem Terpadu Administrasi SPJ BOS/BOSP  
**Increment:** B7 — `verify_local.py` penuh dan laporan baseline  
**Tanggal:** 31 Desember 2026  
**Status:** Baseline lokal terverifikasi; bukan opini audit eksternal  
**Aturan:** `doc/VALIDATION_BUSINESS_RULES.md` v1.0 draft, `config/rules_arkas.yaml` `0.1.0-baseline`

---

## 1. Ruang Lingkup

B7 menutup rangkaian baseline B0–B7:

1. B0: scaffold dan gate lokal.
2. B1: kontrak, konfigurasi, sanitizer.
3. B2: manifest fixture dan generator sintetis.
4. B3: parser PDF BKU Umum.
5. B4: normalizer dan grouping.
6. B5: validator, rekonsiliasi, metrik.
7. B6: pipeline, registry SQLite, exporter workbook, archive, CLI, dan Streamlit.
8. B7: verifikasi lokal terpadu dan laporan baseline.

`verify_local.py` sekarang menjalankan pemeriksaan scaffold, hash fixture, fixture sintetis, golden lokal Agustus/September, metrik, gate ekspor/arsip, registry idempoten, dan verifikasi arsip.

Laporan ini tidak menyatakan aplikasi lulus audit eksternal. SHA-256 hanya pemeriksaan integritas byte, bukan bukti autentisitas pembuat dokumen.

---

## 2. Lingkungan Verifikasi

Lingkungan eksekusi pada mesin pengembang:

| Komponen | Versi / Nilai |
|---|---|
| OS | Windows 10 `10.0.19045` |
| Python | `3.14.6` (`py -3`) |
| pytest | `9.1.1` |
| Streamlit | `1.69.0` |
| pdfplumber | `0.11.11` |
| openpyxl | `3.1.5` |
| PyYAML | `6.0.5` |
| Platform Python | 64-bit AMD64 |

Perintah standar di repositori:

```powershell
py -3 -m pytest -q
py -3 verify_local.py
```

---

## 3. Hasil Verifikasi Lokal

### 3.1 `verify_local.py`

Hasil final pada mesin dengan fixture golden lokal tersedia:

```text
checks=162
blocked=0
failures=0
verify_local: B7 baseline checks OK
```

Rincian cakupan:

- 5 pemeriksaan scaffold/config/enum/sanitizer/kontrak.
- Hash seluruh entri manifest yang file-nya tersedia.
- 9 PDF sintetis yang diparse/dinormalisasi/divalidasi.
- 5 PDF malformed yang ditolak parser.
- 1 database SQLite legacy sebagai fixture.
- Pipeline draft, workbook 9 sheet, arsip ZIP + manifest, dan registry idempoten untuk fixture valid.
- Gate final ekspor untuk fixture `WARN` dan `FAIL`.
- Gate final arsip untuk fixture `FAIL`.
- Golden Agustus 2026 dan September 2026: hash, jumlah baris, total masuk/keluar, saldo akhir, sub-ledger kas/bank, chain antarperiode, workbook, arsip, dan registry idempoten.

Pada clone publik tanpa `bahan pelatihan app/`, golden asli tidak tersedia. `verify_local.py` mencatat `[BLOCKED]` untuk golden tersebut dan tetap menjalankan seluruh fixture sintetis; golden tidak pernah diklaim sebagai fixture publik.

### 3.2 Suite pytest

```text
85 passed in 34.46s
```

Suite mencakup unit, contract workbook, integrasi pipeline/CLI/Streamlit, migrasi SQLite legacy, dan security export/archive.

---

## 4. Hasil Fixture Sintetis

Status validasi baseline yang diharapkan dan diverifikasi:

| Fixture | Baris | Status | Alasan / cakupan |
|---|---:|---|---|
| `synthetic_valid_single.pdf` | 6 | `PASS` | Alur normal, opening balance nol, penerimaan, belanja, bunga, pajak bunga. |
| `synthetic_opening_positive.pdf` | 2 | `PASS` | Saldo awal 150.000 dari kolom saldo; tidak dihitung sebagai penerimaan. |
| `synthetic_multipage.pdf` | 21 | `PASS` | Multi-halaman, repeated header, multiline rekening. |
| `synthetic_header_reordered.pdf` | 21 | `PASS` | Header halaman kedua berubah urutan; hasil normalisasi/validasi konsisten. |
| `synthetic_anomaly.pdf` | 8 | `WARN` | Duplikat bukti, kode rekening kosong/tidak dikenal, tanggal luar periode, row-side ganda. |
| `synthetic_tax_cross_period.pdf` | 5 | `WARN` | Pajak lintas tanggal/bulan; pairing tetap `UNPAIRED` karena kebijakan TBD. |
| `synthetic_edge_rows.pdf` | 11 | `FAIL` | Saldo berjalan dan saldo akhir cocok, tetapi footer `Jumlah` sintetis tidak memasukkan baris koreksi negatif sehingga footer vs agregat selisih 5.000. |
| `synthetic_columns_7.pdf` | 2 | `FAIL` | Variasi 7 kolom menyebabkan pemetaan/ekstraksi bergeser; saldo berjalan dan saldo akhir tidak cocok. |
| `malformed_broken_table.pdf` | 2 | `WARN` | Fallback text layer; baris tetap dipertahankan dengan status `PARTIAL` dan temuan footer/kelengkapan. |

Fixture malformed yang ditolak parser:

- `malformed_not_pdf.pdf`
- `malformed_empty.pdf`
- `malformed_truncated.pdf`
- `malformed_scan_only.pdf`
- `malformed_corrupt.pdf`

Catatan penting: `synthetic_edge_rows.pdf` sengaja memiliki baris koreksi negatif `(5.000)` dan `5.000-`. Generator footer sintetis hanya menjumlahkan string digit positif, sehingga footer tidak memasukkan koreksi negatif. Validator dengan benar menghasilkan `BR-BAL-004`, `BR-BAL-005`, `BR-REC-001`, dan `BR-REC-002`; saldo berjalan tetap cocok karena koreksi negatif memang memengaruhi saldo. Fixture tidak diubah hanya untuk membuat status menjadi `PASS`.

---

## 5. Hasil Golden Lokal

Golden hanya tersedia di lingkungan lokal/pengembangan dan tidak masuk repositori publik.

| Fixture ID | Periode | Baris | Total masuk | Total keluar | Saldo akhir | Hasil |
|---|---|---:|---:|---:|---:|---|
| `bku_umum_2026_08` | 2026-08 | 36 | 61.479.200 | 16.969.500 | 44.509.700 | `PASS` |
| `bku_umum_2026_09` | 2026-09 | 57 | 49.540.900 | 13.151.000 | 36.389.900 | `PASS` |

Pemeriksaan tambahan golden:

- Hash PDF cocok dengan `tests/fixtures/real_manifest.json`.
- `source_sha256` pada setiap detail dan row link cocok dengan hash sumber.
- Sub-ledger:
  - Agustus: bank 37.440.000 + tunai 7.069.700 = BKU 44.509.700.
  - September: bank 32.440.000 + tunai 3.949.900 = BKU 36.389.900.
- Chain September: saldo awal 44.509.700 sama dengan saldo akhir Agustus.
- Workbook golden memiliki 9 sheet kontrak.
- Arsip golden terverifikasi dengan manifest SHA-256.
- Reprocess dengan `(sha256_pdf, rules_hash)` sama tidak menambah baris `documents`.

Selain golden, suite regression lokal mencakup 13 PDF BKU Umum yang terdaftar pada manifest. Seluruh 13 dokumen tersebut tidak menghasilkan validation `FAIL` pada implementasi B5/B6.

---

## 6. Kontrak Output dan Gate

### 6.1 Workbook

Workbook draft memiliki sheet:

1. `Metadata`
2. `Ringkasan`
3. `Rekonsiliasi`
4. `Detail`
5. `Grup`
6. `Akun`
7. `Pajak`
8. `RowLinks`
9. `Temuan`

Nilai uang ditulis sebagai integer. String yang diawali `=`, `+`, `-`, `@`, tab, atau control/whitespace berbahaya di-escape. Nilai numerik negatif yang memang bertipe integer tetap numerik.

### 6.2 Arsip

Arsip draft berisi:

- PDF sumber;
- workbook draft;
- metadata proses;
- `manifest.json` dengan path, ukuran, SHA-256, peran file, rules hash, status validasi, dan cakupan.

Verifikasi arsip menolak manifest kosong, path traversal, path absolut, path duplikat, file hilang, file ekstra, ukuran tidak cocok, dan hash tidak cocok.

### 6.3 Gate final

- `PASS`: draft dapat diteruskan ke review; bukan persetujuan workflow.
- `WARN`: draft/debug boleh; output final dan arsip final ditahan karena `warn_final_policy: TBD`.
- `FAIL`: output final dan arsip final diblokir; draft diagnostik tetap tersedia dengan label `DRAFT_DEBUG`.
- Export final terverifikasi juga mensyaratkan workflow `TERVERIFIKASI`, yang belum diimplementasikan pada baseline ini.

---

## 7. Penyimpanan dan Kompatibilitas Legacy

`src/storage_sqlite.py` mempertahankan tabel `documents` legacy dengan kolom:

```text
id, sha256_pdf, rules_hash, nama_file, status_validasi,
error_count, warning_count, saldo_akhir, metadata_json,
summary_json, processed_at
```

Constraint unik tetap:

```sql
UNIQUE (sha256_pdf, rules_hash)
```

Pengujian migrasi menggunakan salinan `tests/fixtures/synthetic/legacy_documents.sqlite`, bukan database aktif. Hasil:

- Skema dan constraint legacy tidak berubah.
- Record legacy `id=1` tetap ada.
- Upsert dokumen baru idempoten pada key `(sha256_pdf, rules_hash)`.
- PRAGMA baseline: WAL, `synchronous=NORMAL`, `busy_timeout=30000`, foreign keys ON.

Tabel relasional penuh (`processing_runs`, `transaction_groups`, `transaction_lines`, `validation_runs`, dll.) tetap target F3 dan belum diklaim sebagai implementasi B6/B7.

---

## 8. Batasan dan Keputusan Terbuka

Baseline ini sengaja tidak menyelesaikan item berikut:

1. **Kebijakan WARN final/arsip:** masih `TBD`; default implementasi menahan output final.
2. **Pairing pajak dan carry-over:** masih `TBD`; tax controls bersifat konservatif `UNPAIRED`.
3. **Workflow, lock, reopen, override:** diverifikasi pada F1 setelah inventaris schema aktual.
4. **Database transaksi terpusat:** F3; B6 hanya registry `documents` legacy.
5. **Daftar resmi kode rekening:** belum tersedia; kode asli dipertahankan dan format tidak dikenal diberi `BR-TRX-012`.
6. **Template laporan/kuitansi resmi:** belum diverifikasi; output B6 adalah workbook draft.
7. **Tanda tangan arsip:** SHA-256 bukan tanda tangan digital atau anchor kepercayaan.
8. **Data asli:** PDF asli, `doc/`, dan identifier sekolah/orang tidak masuk repositori publik.

---

## 9. Reproduksi

Dari root repositori:

```powershell
py -3 -m pytest -q
py -3 verify_local.py
```

Verifikasi CLI draft:

```powershell
py -3 cli.py tests/fixtures/synthetic/synthetic_valid_single.pdf `
  --db <direktori-sementara>/spjbos.sqlite `
  --export-dir <direktori-sementara>/exports `
  --archive-dir <direktori-sementara>/archives
```

Pada clone publik, bagian golden akan berstatus `BLOCKED` karena file referensi lokal tidak didistribusikan. Seluruh pemeriksaan sintetis, kontrak, security, registry, dan pipeline tetap dapat dijalankan.

---

## 10. Riwayat Perubahan

| Versi | Tanggal | Perubahan |
|---|---|---|
| B7 baseline | 31 Des 2026 | `verify_local.py` penuh, test subprocess verifikasi, laporan baseline B7, dan pencatatan hasil golden/sintetis/gate/registry/arsip. |
