# Rencana Pengembangan: Migrasi Folder Output PO, Penyelarasan Template Meroke & Otomatisasi Surat Pelunasan Kertopaten (H-3)

**Versi Dokumen:** 2.0 (Final — Diselaraskan via `/grill-me`)  
**Tanggal:** 14 Desember 2026  
**Disusun oleh:** Senior Software Engineer & UI/UX Designer  
**Ruang Lingkup:** Sistem `po_reminder` (Finance & PO Workbench v3.0)

---

## 1. Ringkasan Eksekutif & Keputusan Final

Dokumen ini memuat spesifikasi final hasil analisis sistem eksisting, studi dokumen nyata di `D:\PO\2026\`, serta penyelarasan keputusan desain bersama pengguna:

1. **Migrasi Folder Output Dinamis per Tahun (`{year}`):**
   - PO Meroke (`.xlsx`) -> `D:\PO\{year}\Meroke\Generate`
   - PO Kertopaten (`.docx`) -> `D:\PO\{year}\Generate`
   - Pelunasan Kertopaten (`.docx`) -> `D:\PO\{year}\Generate Pelunasan`
   - File lama `generated_po/Meroke/2026/PO MEROKE TGL 9 Desember 2026.xlsx` dihapus (tidak perlu dimigrasi).
2. **Penyelarasan Template Kolom PO Meroke (`.xlsx`):**
   - Lebar kolom `A..R`, merged cells header (`A1:A2`, `B1:Q1`, `B2:Q2`), font, border, dan layout disamakan persis dengan file PO Meroke asli di `D:\PO\2026\Meroke\`, sedangkan label satuan Total berat pada kolom `F` tetap **`Kg`** agar akurat dengan angkanya.
3. **Auto-Generate Surat Pelunasan Kertopaten (H-3):**
   - Mendukung **Pelunasan Biasa** (dengan rincian item produk) dan **Pelunasan + Fee** (tanpa rincian item, mendukung potongan multi-bulan Fee).
   - **Shared Annual Counter (`sm-XX`):** PO Kertopaten dan Pelunasan Kertopaten berbagi **1 nomor urut bersama** per tahun yang otomatis reset mulai dari **`01`** pada tahun baru (mengikuti tahun `po_date` untuk PO dan tahun `pay_date` untuk Pelunasan).
   - **Otomasi H-3 + Catch-Up:** Pada `trigger_date(pay_date, 3, holidays) <= today` untuk semua PO Kertopaten berstatus `scheduled` yang belum memiliki file pelunasan, sistem otomatis membuat **Pelunasan Biasa** di `D:\PO\{year}\Generate Pelunasan`.
   - **Revisi ke `+ Fee` Tanpa Bakar Nomor:** Jika ternyata ada potongan Fee, user menginput 1..N baris Fee di Web UI lalu klik **Regenerate** -> nomor `sm-XX` tetap dipertahankan, file lama (`sm-XX PELUNASAN PO.YY.docx`) otomatis diganti menjadi `sm-XX PELUNASAN + Fee PO.YY.docx`.
   - **Auto-Sync saat Reschedule:** Jika tanggal bayar (`pay_date`) digeser di Web Dashboard setelah file pelunasan terbuat, sistem **otomatis meng-update/regenerate file `.docx`** dengan tanggal bayar baru dan nomor `sm-XX` yang sama.

---

## 2. Analisis Mendalam Sistem Eksisting

### 2.1 Kondisi Arsitektur Saat Ini
- **`po_generator.py`:** `resolve_output_dir(cfg, root, vendor, po_date)` sudah mendukung `meroke_output_dir` dan `kertopaten_output_dir`, tetapi belum mendukung placeholder `{year}`, belum diaktifkan di `config.toml`, dan belum diekspos di halaman Pengaturan Web UI.
- **Database (`data/po_reminder.db`):** Memuat 63 `payments`, 5 `po_documents`, 101 `products`, dan `po_sequences` (`kertopaten`, `2026`, `last_seq=52`).
- **Otomasi Harian (`run_daily.bat`):** Menjalankan `ingest --archive arsip` diikuti `remind --send`.
- **Pengingat (`reminders.py`):** Sudah memiliki `trigger_date(pay_date, lead, holidays)` berbasis `previous_business_day()`.

### 2.2 Temuan Kritis & Mitigasi
1. **Folder Output Berada di Dalam `inbox.dirs` (Rekursif):**
   `inbox.dirs` memindai `D:/PO/2026` dan `D:/PO/2026/Meroke` secara rekursif.
   - **Mitigasi:** Normalisasi path case-insensitive Windows (`os.path.normcase`) di `ledger.is_generated_file()` untuk file PO hasil generate; file pelunasan sudah otomatis diabaikan oleh `inbox.ignore` (`"pelunasan"`), dan `Generate Pelunasan` juga bisa ditambahkan ke `ignore_dirs` untuk keamanan ganda.
2. **Kasus Lintas Tahun (Cross-Year Payment):**
   Di database aktif, PO `47/TM/XI/2026` memiliki `pay_date = 2027-01-04` (H-3 jatuh pada `2027-01-01` libur -> dimajukan ke `2026-12-31`). Tahun folder (`D:\PO\2027\Generate Pelunasan`) dan reset nomor surat (`01/TM/I/2027` / `sm-01`) wajib mengikuti **tahun `pay_date`**.
3. **PO Legacy (Manual / `.doc`) Tanpa `po_line_items`:**
   Contoh: PO `46/TM/X/2026` (`sm-46 PO KERTOPATEN.doc`, `pay_date = 2026-12-17`, tepat H-3 hari ini) tidak ada di tabel `po_documents`. Generator Pelunasan Biasa wajib memiliki **ekstraktor item fallback** yang membaca langsung file sumber `.doc`/`.docx` asli di `D:\PO\{year}\`.

---

## 3. Studi Format Dokumen Nyata

### 3.1 Perbandingan PO Meroke Asli vs Generator Saat Ini
Berdasarkan perbandingan `D:\PO\2026\Meroke\PO MEROKE TGL 5 Desember 2026.xlsx` & `27 November 2026.xlsx`:
- **Lebar Kolom Asli (`A..R`):**
  `A: 7.33`, `B: 7.11`, `C: 6.55`, `D: 1.44`, `E: 9.33`, `F: 7.33`, `G: 2.44`, `H: 10.55`, `I: 8.43`, `J: 12.66`, `K: 7.11`, `L: 12.66`, `M: 7.89`, `N: 3.89`, `O: 8.43`, `P: 12.66`, `Q: 16.11`, `R: 3.55`.
- **Merged Cells Header:** `A1:A2`, `B1:Q1`, `B2:Q2` (judul di `B1:Q1`).
- **Baris Item & Total:** Ton/Kg di atas (`A{r}:B{r}` merged, `C{r} = "Ton"`), Dus di bawah (`A{r}=qty`, `B{r}="Dus"`, `C{r}=" /"`, `E{r}=formula kg`, `F{r}="Kg"`), baris Total `B{tot}:E{tot}` merged (formula total kg), `F{tot} = "Kg"`, `L{tot}:N{tot}` merged `"Jumlah"`, `P{tot} = "= Rp"`, `Q{tot} = "=SUM(...)"`, `R{tot} = ",-"`.

### 3.2 Perbandingan Surat Pelunasan Biasa vs Pelunasan + Fee Kertopaten
Berdasarkan 8 file nyata (`sm-50`, `sm-48`, `sm-45`, `sm-43`, `sm-41`, `sm-30`, `sm-27`, `sm-06`):
- **Layout & Tipografi:** Kertas Letter (`21.6 x 27.9 cm`), margin T/B/L/R `2.5 / 2.5 / 1.3 / 2.6 cm`, font `Arial` (`8 pt` isi, `9 pt` header), 6 paragraf kop + 1 tabel `3x1`.

| Elemen | Varian A: Pelunasan Biasa | Varian B: Pelunasan + Fee |
|---|---|---|
| **Nama File** | `sm-{seq} PELUNASAN PO.{po_num}.docx` | `sm-{seq} PELUNASAN + Fee PO.{po_num}.docx` |
| **Nomor Surat** | `Nomor : {seq}/TM/{ROMAWI_PAY}/{YYYY_PAY}` | Sama |
| **Tanggal Surat** | `{DD} {Bulan} {YY}` (dari `pay_date`) | Sama |
| **Perihal** | `Pembayaran / Pelunasan PO.{po_num}` | Sama (tanpa `+ Fee`) |
| **Nominal Pembuka** | `Rp {po_total},- ({Terbilang po_total})` | `Rp {net_transfer},- ({Terbilang net_transfer})` |
| **Blok Rincian (Row 0)** | `PO. No. {po_id} :` + `Kios Tani Makmur – Jl. Kopo No. 316 Bandung` + **seluruh baris item produk** (item terakhir bergaris bawah) + `{total_ton} Ton JUMLAH = Rp {po_total},-` | **Tanpa rincian item.** Menampilkan:<br>- `PO. No. {po_id}: = Rp {po_total},-`<br>- `Diperhitungkan :`<br>- **1..N baris Fee**: `Fee untuk Tani Makmur bulan {label} : = Rp {fee}, = Rp {fee},-`<br>- `JUMLAH = Rp {total_fee},-`<br>- `JUMLAH YG DITRANSFER = Rp {net_transfer},-` |
| **Blok Transfer (Row 1)** | `Tgl {DD/MM/YYYY} : TR ke A/C. an. PT. Kertopaten Kencana = Rp {po_total},-`, `JUMLAH`, `== LUNAS ==`, TTD Direktur | Sama, nominal memakai `{net_transfer}` |

---

## 4. Spesifikasi Teknis & Konfigurasi

### 4.1 Konfigurasi (`config.toml` & `config.example.toml`)
```toml
[po_generator]
output_dir = "generated_po"
meroke_output_dir = "D:/PO/{year}/Meroke/Generate"
kertopaten_output_dir = "D:/PO/{year}/Generate"
...

[settlement]
enabled = true
vendors = ["kertopaten"]
lead_days = 3
output_dir = "D:/PO/{year}/Generate Pelunasan"
```
- `resolve_output_dir()` dan `resolve_settlement_dir()` akan mengganti `{year}` dengan `str(target_date.year)` (`po_date.year` untuk PO, `pay_date.year` untuk Pelunasan), lalu memastikan direktori dibuat otomatis.

### 4.2 Template Dokumen Baru (`po_reminder/templates/`)
1. `kertopaten_pelunasan_base.docx` (berbasis `sm-50 PELUNASAN PO.44.docx`)
2. `kertopaten_pelunasan_fee_base.docx` (berbasis `sm-48 PELUNASAN + Fee PO.42.docx`)

### 4.3 Utilitas Terbilang (`po_reminder/textutil.py`)
- Fungsi `terbilang_idr(amount: Decimal | int) -> str` (stdlib murni, mendukung hingga triliunan, ejaan resmi Indonesia: `seratus`, `seribu`, `sebelas`, huruf awal kapital, akhiran `rupiah`).

### 4.4 Skema Database (`po_reminder/ledger.py`)
Tabel baru `settlement_documents`:
```sql
CREATE TABLE IF NOT EXISTS settlement_documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  po_id TEXT NOT NULL UNIQUE,
  vendor TEXT NOT NULL DEFAULT 'kertopaten',
  seq_number INTEGER NOT NULL,
  settlement_no TEXT NOT NULL,
  settlement_date TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'regular',   -- 'regular' | 'with_fee'
  po_total TEXT NOT NULL,
  fees_json TEXT NOT NULL DEFAULT '[]',   -- [{"label":"September 2026","amount":"4400000"}]
  fee_total TEXT NOT NULL DEFAULT '0',
  net_transfer TEXT NOT NULL,
  file_name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  items_source TEXT NOT NULL DEFAULT '',  -- 'po_documents' | 'source_file' | 'summary_fallback'
  trigger_source TEXT NOT NULL DEFAULT 'auto_h3',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 4.5 Shared Annual Counter (`sm-XX`, Reset `01` tiap Tahun)
- `Ledger.peek_next_sequence("kertopaten", year)` mengambil `max(...)` dari:
  1. `po_sequences` (`vendor='kertopaten' AND year=?`)
  2. `payments` (`po_id` dengan tahun `year`)
  3. `po_documents` (`seq_number` pada tahun `year`)
  4. `settlement_documents` (`seq_number` pada tahun `substr(settlement_date, 1, 4) == str(year)`)
  5. *(Sinkronisasi opsional)* file `sm-(\d+)...` di folder `D:\PO\{year}` dan subfolder Generate-nya bila folder ada.
- Jika belum ada data pada `year` tersebut (mis. awal 2027), `best = 0` -> nomor urut pertama adalah **`1`** (diformat `01` -> `sm-01`, `01/TM/I/2027`).

### 4.6 Modul `po_reminder/settlement.py`
- `extract_items_for_settlement(payment, ledger, cfg)`:
  1. Cek `po_documents` + `po_line_items` terlebih dahulu.
  2. Fallback: cari `payment.source_file` di `inbox.dirs` & `kertopaten_output_dir`, baca `.docx`/`.doc`, ekstrak blok baris item antara `Kios Tani Makmur` dan `JUMLAH`.
  3. Fallback aman: baris ringkasan `PO. No. {po_id} = Rp {total},-` bila file asli tidak ditemukan.
- `generate_settlement_for_po(po_id, ledger, cfg, mode="regular", fees=None, trigger_source="auto_h3", seq_override=None)`:
  - Jika record `settlement_documents` untuk `po_id` sudah ada:
    - Pertahankan `seq_number` lama (kecuali `settlement_date.year` berubah lintas tahun, maka ambil sequence baru untuk tahun baru).
    - Hapus file lama di disk bila nama/path berubah (mis. `PELUNASAN` -> `PELUNASAN + Fee`, atau pindah folder tahun).
  - Buat file `.docx` baru di `D:\PO\{pay_date.year}\Generate Pelunasan`.
  - Simpan/update `settlement_documents`, commit sequence, tambahkan/perbarui lampiran di Detail Drawer, dan tulis `audit_logs`.
- `run_auto_settlements(ledger, cfg, today, dry_run=False)`:
  - Ambil semua `payments` dengan `vendor in settlement.vendors` dan `status == 'scheduled'`.
  - Jika `trigger_date(p.pay_date, lead_days, holidays) <= today` dan belum ada di `settlement_documents` -> panggil `generate_settlement_for_po(..., mode="regular", trigger_source="auto_h3")`.
- **Hook Reschedule (`web_api.py` `/api/payments/reschedule`):**
  - Setelah `ledger.reschedule()` berhasil, jika PO Kertopaten tersebut sudah memiliki record `settlement_documents`, langsung panggil `generate_settlement_for_po()` dengan `mode` dan `fees` yang sudah tersimpan sehingga tanggal surat & tanggal transfer di `.docx` otomatis ter-update.

### 4.7 Integrasi CLI, `run_daily.bat`, & Notifikasi Email
- CLI baru: `python -m po_reminder generate-settlements [--today YYYY-MM-DD] [--po PO_ID] [--dry-run]`.
- `run_daily.bat`: Jalankan `ingest --archive arsip` -> `generate-settlements` -> `remind --send`.
- `reminders.py`: Pada email pengingat H-3 / hari ini, tampilkan catatan singkat nama file surat pelunasan yang sudah siap untuk PO Kertopaten terkait.

---

## 5. Rancangan UI/UX (Finance & PO Workbench v3.0)

1. **Daftar PO (`view-orders`) & Prioritas Terdekat (`view-dashboard`):**
   - Pill status pelunasan khusus vendor Kertopaten:
     - `Belum dibuat` (abu-abu lembut)
     - `📄 Pelunasan Siap` (hijau sage, klik untuk unduh langsung)
     - `📄 Pelunasan + Fee` (biru/teal)
2. **Detail Drawer PO:**
   - Kartu **"Surat Pelunasan Kertopaten"** menampilkan Nomor Surat, Tanggal Bayar, Mode, Ringkasan (`Total PO`, `Potongan Fee`, `Jumlah Ditransfer`), dan Path File.
   - Tombol aksi: **"Buat Surat Pelunasan"** (bila belum ada) atau **"⬇ Unduh .docx"** + **"✎ Atur Fee / Regenerate"** (bila sudah ada).
3. **Modal "Editor Surat Pelunasan Kertopaten":**
   - Segmented control: **Pelunasan Biasa (Rincian Item)** vs **Pelunasan + Fee (Potongan)**.
   - Dynamic fee rows: `[Bulan/Periode, mis. "September 2026"]` + `[Nominal Rp]` + hapus baris + **`+ Tambah Bulan Fee`**.
   - Sticky live summary: `Total PO`, `- Total Fee`, `= JUMLAH YG DITRANSFER`, dan kotak **Preview Terbilang** secara real-time + validasi `Total Fee < Total PO`.
4. **Halaman Pengaturan (`view-settings`):**
   - Input path output dinamis: **Folder PO Meroke**, **Folder PO Kertopaten**, **Folder Pelunasan Kertopaten** (mendukung `{year}`), toggle **Auto-Generate Pelunasan H-3**, input **Lead Days** (`3`), dan tombol **"Jalankan Cek & Buat Pelunasan H-3 Sekarang"**.

---

## 6. Pemetaan File & Tahapan Implementasi

| Fase | File Terkait | Target Keluaran |
|---|---|---|
| **Fase 1** | `config.toml`, `config.example.toml`, `po_generator.py`, `service.py`, `ledger.py`, hapus file lama `generated_po/Meroke/2026/...` | Migrasi folder output dinamis `{year}`, penyamaan persis template kolom PO Meroke `.xlsx`, & normalisasi anti double-ingest |
| **Fase 2** | `templates/kertopaten_pelunasan_base.docx`, `templates/kertopaten_pelunasan_fee_base.docx`, `textutil.py`, `ledger.py` | 2 template resmi, `terbilang_idr()`, tabel `settlement_documents`, & shared sequence counter reset `01` tiap tahun |
| **Fase 3** | `settlement.py`, `cli.py`, `run_daily.bat`, `reminders.py` | Generator Pelunasan Biasa (termasuk ekstraktor item legacy `.doc`/`.docx`), generator `+ Fee` multi-baris, auto-generate H-3 + catch-up, & info di email pengingat |
| **Fase 4** | `web_api.py`, `web/index.html`, `web/app.js`, `web/styles.css` | API `/api/settlements/*`, auto-regenerate saat reschedule, badge Daftar PO, kartu Detail Drawer, Modal Editor `+ Fee` + live Terbilang, & UI Pengaturan |
| **Fase 5** | `tests/test_settlement.py`, uji `pytest` & simulasi data nyata | Verifikasi seluruh unit & integration test (termasuk `terbilang`, multi-fee, shared counter, cross-year 2027 reset `01`, H-3 libur, dan template Meroke) |
