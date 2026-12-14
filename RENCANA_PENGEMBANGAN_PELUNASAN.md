# Rencana Pengembangan: Migrasi Folder Output PO & Otomatisasi Surat Pelunasan Kertopaten (H-3)

**Versi Dokumen:** 1.0  
**Tanggal:** 14 Desember 2026  
**Disusun oleh:** Senior Software Engineer & UI/UX Designer  
**Ruang Lingkup:** Sistem `po_reminder` (Finance & PO Workbench v3.0)

---

## 1. Ringkasan Eksekutif

Dokumen ini merinci analisis teknis, studi format dokumen nyata, arsitektur sistem, dan rancangan UI/UX untuk dua peningkatan utama pada sistem **PO Reminder & Photo-to-PO Workbench**:

1. **Migrasi Folder Output Hasil Generate PO:**
   - PO Meroke (`.xlsx`) -> `D:\PO\2026\Meroke\Generate`
   - PO Kertopaten (`.docx`) -> `D:\PO\2026\Generate`
2. **Fitur Auto-Generate Surat Pelunasan Kertopaten (H-3 sebelum tanggal pembayaran):**
   - Mendukung dua varian format resmi perusahaan: **Pelunasan Biasa** dan **Pelunasan + Fee** (termasuk multi-baris potongan fee dari beberapa bulan).
   - Terpicu otomatis pada **H-3 hari kerja sebelum `pay_date`** (selaras dengan jadwal pengingat harian), sekaligus dapat dibuat lebih awal atau direvisi (ditambahkan potongan Fee / diubah tanggal bayar) melalui Web Workbench tanpa merusak nomor urut surat.

---

## 2. Analisis Mendalam Sistem Eksisting

Berdasarkan audit menyeluruh terhadap kode sumber (`po_reminder/`), konfigurasi (`config.toml`), database SQLite (`data/po_reminder.db`), dan folder dokumen nyata (`D:\PO\2026\`), berikut temuan arsitektural utama dan risiko yang harus ditangani sejak desain:

### 2.1 Kondisi Arsitektur Saat Ini
- **Penyimpanan Output PO (`po_generator.py`):**
  Fungsi `resolve_output_dir(cfg, root, vendor, po_date)` sebenarnya **sudah mendukung** override per vendor via kunci `meroke_output_dir` dan `kertopaten_output_dir` di bagian `[po_generator]` pada `config.toml`. Namun saat ini belum diaktifkan di `config.toml` dan belum diekspos di halaman Pengaturan Web UI (`index.html` / `app.js`).
- **Database (`data/po_reminder.db`):**
  Saat ini memuat 63 record `payments`, 5 `po_documents`, 101 `products`, dan `po_sequences` (`kertopaten`, `2026`, `last_seq=52`).
- **Otomasi Harian (`run_daily.bat`):**
  Menjalankan `python -m po_reminder ingest --archive arsip` diikuti `python -m po_reminder remind --send`.
- **Pengingat (`reminders.py`):**
  Sudah memiliki `lead_days = [7, 3, 1, 0]` dan fungsi `trigger_date(pay_date, lead, holidays)` berbasis `previous_business_day()` yang mundur ke hari kerja sebelumnya bila H-3 jatuh di akhir pekan atau hari libur nasional.

### 2.2 Temuan Kritis & Risiko Tersembunyi
1. **Folder Output Baru Berada di Dalam `inbox.dirs` (Rekursif):**
   `config.toml` saat ini mendaftarkan `dirs = ["inbox", "D:/PO/2026/Meroke", "D:/PO/2026"]`. Karena `collect_files()` memindai secara rekursif:
   - File PO baru di `D:\PO\2026\Generate` dan `D:\PO\2026\Meroke\Generate` akan ikut terpindai saat `ingest`.
   - **Mitigasi eksisting:** `service.py` mengecek `ledger.is_generated_file(f.name, str(f.resolve()))` sehingga file dari Photo-to-PO dilewati, dan `inbox.ignore` sudah memuat `"pelunasan"` sehingga file pelunasan tidak akan di-ingest sebagai PO baru.
   - **Risiko tersisa:** Jika user mengganti nama file secara manual di dalam folder `Generate` atau memindahkan file, bisa terjadi re-ingest. Direkomendasikan menambahkan proteksi konsisten serta memastikan `archive_files` tetap hanya memindahkan file di dalam root proyek (sudah aman via `is_relative_to(root)`).
2. **Nomor Urut Surat Kertopaten (`sm-XX`) Bersifat Global/Shared:**
   Dari isi direktori `D:\PO\2026\`:
   - `sm-47 PO KERTOPATEN.docx` -> `47/TM/XI/2026`
   - `sm-48 PELUNASAN + Fee PO.42.docx` -> `48/TM/XI/2026`
   - `sm-49 PO KERTOPATEN.docx` -> `49/TM/XI/2026`
   - `sm-50 PELUNASAN PO.44.docx` -> `50/TM/XI/2026`
   - `sm-51 PO KERTOPATEN.docx`, `sm-52 PO KERTOPATEN.docx`
   
   **Artinya:** Surat PO Kertopaten dan Surat Pelunasan Kertopaten berbagi **satu sequence tahunan yang sama**. Saat ini `ledger.peek_next_sequence()` hanya memeriksa tabel `payments` dan `po_documents`, belum memeriksa surat pelunasan maupun file `sm-XX` di disk. Jika tidak disatukan, nomor surat akan bentrok!
3. **Kasus Lintas Tahun (Cross-Year Payment):**
   Ditemukan langsung di database aktif:
   - PO `47/TM/XI/2026` (pickup `2026-11-18`) memiliki `pay_date = 2027-01-04`.
   - H-3 dari `2027-01-04` adalah `2027-01-01` (Libur Tahun Baru) -> dimajukan ke **`2026-12-31`**.
   - Sesuai bukti historis (`sm-06 PELUNASAN + Fee PO.48.doc`: PO tahun 2025 `48/TM/XI/2025` yang dibayar `05/02/2026` memakai nomor surat `06/TM/II/2026`), **tahun & reset nomor urut surat pelunasan harus mengikuti tahun `pay_date`**, bukan tahun pembuatan PO maupun tahun saat H-3 berjalan!
4. **Sumber Rincian Item untuk PO Legacy (Manual / `.doc`):**
   Contoh nyata: PO `46/TM/X/2026` (`sm-46 PO KERTOPATEN.doc`, `pay_date = 2026-12-17`, tepat H-3 hari ini!) tidak dibuat melalui Photo-to-PO sehingga tidak memiliki baris di tabel `po_line_items`. Generator pelunasan **wajib** memiliki mekanisme fallback untuk mengekstrak rincian item dari file PO sumber asli di `D:\PO\2026\`.

---

## 3. Studi Mendalam Format Dokumen Nyata (Pelunasan vs Pelunasan + Fee)

Analisis dilakukan terhadap 8 dokumen aktual di `D:\PO\2026\`:
- **Pelunasan Biasa:** `sm-50 PELUNASAN PO.44.docx`, `sm-45 PELUNASAN PO.40.doc`, `sm-41 PELUNASAN PO. 36.doc`, `sm-30 PELUNASAN PO. 23.doc`
- **Pelunasan + Fee:** `sm-48 PELUNASAN + Fee PO.42.docx`, `sm-43 PELUNASAN + Fee PO.39.doc`, `sm-27 PELUNASAN + Fee PO.21.doc`, `sm-06 PELUNASAN + Fee PO.48.doc`

### 3.1 Spesifikasi Layout & Tipografi
- **Ukuran Kertas:** Letter (`21.6 x 27.9 cm`), Margin: Atas `2.5 cm`, Bawah `2.5 cm`, Kiri `1.3 cm`, Kanan `2.6 cm`.
- **Font:** `Arial` (ukuran `8 pt` pada isi tabel/rincian, `9 pt` / default pada header surat).
- **Struktur XML:** 6 paragraf header di atas tabel, diikuti **1 tabel berukuran 3 baris x 1 kolom** (`Row 0`: isi surat & rincian; `Row 1`: rincian transfer, `== LUNAS ==`, penutup & tanda tangan; `Row 2`: kosong).

### 3.2 Perbandingan Detail Kedua Varian

| Elemen Dokumen | Varian A: Pelunasan Biasa | Varian B: Pelunasan + Fee |
|---|---|---|
| **Nama File** | `sm-{seq} PELUNASAN PO.{po_num}.docx` | `sm-{seq} PELUNASAN + Fee PO.{po_num}.docx` |
| **Nomor Surat** | `Nomor : {seq}/TM/{ROMAWI_PAY}/{YYYY_PAY}` | Sama |
| **Tanggal Surat** | `{DD} {Bulan} {YY}` (mengikuti `pay_date`) | Sama |
| **Perihal** | `Pembayaran / Pelunasan PO.{po_num}` | Sama (`Perihal` tetap tanpa `+ Fee`) |
| **Tujuan Surat** | `BPK. HERMAWAN SUTANTIO` / `PT. Kertopaten Kencana` / `Jl. Ambengan No. 20` / `SURABAYA` | Sama |
| **Nominal di Pembuka** | `Rp {po_total},- ({Terbilang po_total})` | `Rp {net_transfer},- ({Terbilang net_transfer})` |
| **Blok Rincian Tengah** | Referensi `PO. No. {po_id} :`, baris `Kios Tani Makmur – Jl. Kopo No. 316 Bandung`, **seluruh baris item produk** (tonase, nama, kemasan, harga satuan, subtotal; item terakhir bergaris bawah), lalu baris `{total_ton} Ton JUMLAH = Rp {po_total},-` | **Tanpa rincian item.** Menampilkan:<br>1. `PO. No. {po_id}: = Rp {po_total},-`<br>2. `Diperhitungkan :`<br>3. **1..N baris Fee**: `Fee untuk Tani Makmur bulan {Bulan Tahun} : = Rp {fee_i}, = Rp {fee_i},-`<br>4. `JUMLAH = Rp {total_fee},-`<br>5. `JUMLAH YG DITRANSFER = Rp {net_transfer},-` |
| **Blok Transfer (Row 1)** | `Tgl {DD/MM/YYYY} : TR ke A/C. an. PT. Kertopaten Kencana = Rp {po_total},-`<br>`JUMLAH = Rp {po_total},-`<br>`== LUNAS ==` | Sama, namun nominal menggunakan `{net_transfer}` |
| **Penandatangan** | `( Buddy Setiawan )` / `DIREKTUR` (dari `config.toml`) | Sama |

> **Catatan Penting:** Dari `sm-27` dan `sm-43`, satu surat **Pelunasan + Fee** dapat memotong **lebih dari 1 bulan Fee sekaligus** (contoh di `sm-43`: Fee bulan Agustus 2026 Rp 3.875.000 + Fee bulan Mei 2026 Rp 10.500.000 = total potongan Rp 14.375.000). Karena itu, data model Fee wajib berbentuk **array/list dinamis**, bukan satu field tunggal.

---

## 4. Rencana Pengembangan Fitur 1: Migrasi Folder Output Generate PO

### 4.1 Perubahan Konfigurasi (`config.toml` & `config.example.toml`)
Menambahkan path output eksplisit per vendor di bagian `[po_generator]`:
```toml
[po_generator]
output_dir = "generated_po"
meroke_output_dir = "D:/PO/2026/Meroke/Generate"
kertopaten_output_dir = "D:/PO/2026/Generate"
```
- **Perilaku `resolve_output_dir()`:** Saat kunci `<vendor>_output_dir` terisi, file langsung disimpan ke folder tersebut (otomatis dibuat dengan `mkdir(parents=True, exist_ok=True)` bila belum ada).
- **Dynamic Year Placeholder (Opsional tapi Visioner):** Mendukung placeholder `{year}` jika suatu saat user ingin menulis `D:/PO/{year}/Generate` agar otomatis berpindah ke folder `2027` saat pergantian tahun, sambil tetap mendukung path statis seperti `D:/PO/2026/Generate`.

### 4.2 Pembaruan API & Web UI Pengaturan
- `web_api.py` (`GET/POST /api/settings` & `_save_config`): Pastikan `meroke_output_dir` dan `kertopaten_output_dir` dibaca dan dipertahankan saat user menyimpan pengaturan dari Web UI.
- `web/index.html` & `web/app.js`: Tambahkan input **Folder Output PO Meroke** dan **Folder Output PO & Pelunasan Kertopaten** pada halaman **Pengaturan**, serta tampilkan path tujuan aktif di ringkasan hasil generate pada tab **Buat PO (Foto)**.

### 4.3 Proteksi Double-Ingest & Migrasi File Eksisting
- Pastikan `ledger.is_generated_file()` membandingkan path secara case-insensitive di Windows (`os.path.normcase`) agar file di `D:\PO\2026\Generate` tidak pernah ter-ingest ulang saat `run_daily.bat` memindai `D:\PO\2026`.
- Memindahkan file eksisting `generated_po/Meroke/2026/PO MEROKE TGL 9 Desember 2026.xlsx` ke `D:\PO\2026\Meroke\Generate\` dan memperbarui kolom `generated_file_path` di tabel `po_documents` (opsional lewat skrip migrasi satu kali).

---

## 5. Rencana Pengembangan Fitur 2: Auto-Generate File Pelunasan Kertopaten (H-3)

### 5.1 Template Dokumen Resmi
Menyimpan 2 file template bersih di `po_reminder/templates/` (berbasis file asli yang sudah terbukti rapi saat dicetak):
1. `po_reminder/templates/kertopaten_pelunasan_base.docx` (berbasis `sm-50 PELUNASAN PO.44.docx`)
2. `po_reminder/templates/kertopaten_pelunasan_fee_base.docx` (berbasis `sm-48 PELUNASAN + Fee PO.42.docx`)

Pendekatan berbasis template `.docx` asli (identik dengan `kertopaten_base.docx` untuk PO) memastikan tab stops, lebar tabel, garis bawah, margin, dan font Arial 8pt **100% presisi**.

### 5.2 Utilitas Terbilang Bahasa Indonesia
Menambahkan fungsi murni `terbilang_idr(amount: Decimal | int) -> str` di `po_reminder/textutil.py`:
- Mendukung nominal hingga triliunan Rupiah tanpa dependency eksternal (stdlib murni).
- Aturan tata bahasa Indonesia yang tepat: `seratus`, `seribu`, `sebelas`, kapitalisasi huruf pertama kalimat + akhiran `rupiah`.
- Contoh verifikasi dengan data nyata:
  - `114900000` -> `"Seratus empat belas juta sembilan ratus ribu rupiah"` (cocok 100% dengan `sm-50`)
  - `244400000` -> `"Dua ratus empat puluh empat juta empat ratus ribu rupiah"` (cocok 100% dengan `sm-48`)
  - `309925000` -> `"Tiga ratus sembilan juta sembilan ratus dua puluh lima ribu rupiah"` (cocok 100% dengan `sm-43`)

### 5.3 Skema Database SQLite (`ledger.py`)
Menambahkan tabel baru `settlement_documents` (1 record aktif per `po_id`, sehingga idempoten):

```sql
CREATE TABLE IF NOT EXISTS settlement_documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  po_id TEXT NOT NULL UNIQUE,
  vendor TEXT NOT NULL DEFAULT 'kertopaten',
  seq_number INTEGER NOT NULL,
  settlement_no TEXT NOT NULL,         -- mis. "53/TM/XII/2026"
  settlement_date TEXT NOT NULL,       -- YYYY-MM-DD (mengikuti pay_date)
  mode TEXT NOT NULL DEFAULT 'regular',-- 'regular' | 'with_fee'
  po_total TEXT NOT NULL,              -- Decimal string
  fees_json TEXT NOT NULL DEFAULT '[]',-- [{"label":"September 2026","amount":"4400000"}]
  fee_total TEXT NOT NULL DEFAULT '0',
  net_transfer TEXT NOT NULL,          -- po_total - fee_total
  file_name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  items_source TEXT NOT NULL DEFAULT '',-- 'po_documents' | 'source_file' | 'summary_fallback'
  trigger_source TEXT NOT NULL DEFAULT 'auto_h3', -- 'auto_h3' | 'manual_web' | 'cli'
  needs_regenerate INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

### 5.4 Penyelarasan Nomor Urut Bersama (`sm-XX`)
Memperbarui `Ledger.peek_next_sequence("kertopaten", year)` agar mengambil nilai maksimum (`best`) dari **4 sumber** sebelum menambahkan `+ 1`:
1. Tabel `po_sequences` (`vendor='kertopaten' AND year=?`)
2. Tabel `payments` (`po_id` berpola `^(\d+)/TM/.../(\d{4})$`)
3. Tabel `po_documents` (`seq_number` pada tahun terkait)
4. Tabel `settlement_documents` (`seq_number` pada tahun `substr(settlement_date, 1, 4)`)
5. *(Opsional/Sinkronisasi Folder)* Pemindaian ringan nama file `sm-(\d+) ...` di folder `D:\PO\{year}` & `D:\PO\{year}\Generate` agar tidak pernah bentrok dengan file yang dibuat manual di luar aplikasi.

**Kunci Anti-Bakar Nomor saat Revisi:**
- Ketika file pelunasan untuk PO tertentu **sudah pernah dibuat** (mis. `sm-53 PELUNASAN PO.46.docx`) lalu user menambahkan Fee atau menggeser `pay_date`, sistem **mempertahankan `seq_number = 53`**.
- File lama (`sm-53 PELUNASAN PO.46.docx`) dihapus/diganti dengan file baru (`sm-53 PELUNASAN + Fee PO.46.docx`) di `D:\PO\2026\Generate`, dan record `settlement_documents` di-update.

### 5.5 Resolusi Rincian Item untuk Pelunasan Biasa
Saat membuat **Varian A (Pelunasan Biasa)**, sistem mencari rincian item dengan urutan prioritas:
1. **Prioritas 1 (`po_documents` + `po_line_items`):** Jika PO dibuat via Photo-to-PO, langsung pakai data terstruktur dari database.
2. **Prioritas 2 (`source_file` asli di disk):** Cari `payments.source_file` di `inbox.dirs` dan `kertopaten_output_dir`. Baca teksnya (`read_docx` / `read_doc`), ekstrak baris-baris item di antara `Kios Tani Makmur` dan `JUMLAH`, lalu validasi bahwa totalnya cocok dengan `payments.total`.
3. **Prioritas 3 (`summary_fallback`):** Jika file asli tidak ditemukan atau terhapus, cetak baris ringkasan `PO. No. {po_id} = Rp {total},-` dan catat peringatan pada `items_source = 'summary_fallback'` agar tampil badge kuning di UI untuk dicek user.

### 5.6 Logika Otomasi H-3 & Integrasi Pipeline Harian
Konfigurasi baru di `config.toml`:
```toml
[settlement]
enabled = true
vendors = ["kertopaten"]
lead_days = 3
output_dir = "D:/PO/2026/Generate"   # fallback ke po_generator.kertopaten_output_dir
```

**Aturan Trigger (`collect_due_settlements`):**
- Berlaku untuk semua `payments` dengan `vendor == 'kertopaten'` dan `status == 'scheduled'`.
- Hitung tanggal pemicu: `t_date = trigger_date(p.pay_date, lead=3, holidays)` (otomatis mundur ke hari kerja sebelumnya bila H-3 adalah Sabtu/Minggu/Libur Nasional).
- Jika `t_date <= today` dan:
  - Belum ada record di `settlement_documents` -> **Generate otomatis** (mode `regular`, atau `with_fee` jika user sudah pre-input Fee sebelumnya).
  - Sudah ada record tetapi `needs_regenerate == 1` (karena `pay_date` berubah lewat reschedule) -> **Regenerate otomatis** dengan `seq_number` yang sama.
- **Idempotensi:** Jika sudah dibuat dan tidak ada perubahan, dilewati (tidak pernah membuat file ganda).
- **Integrasi CLI & `run_daily.bat`:**
  - Perintah CLI baru: `python -m po_reminder generate-settlements [--today YYYY-MM-DD] [--po PO_ID] [--dry-run]`.
  - Dijalankan otomatis pada `run_daily.bat` (sebelum `remind --send`), dan opsional ikut dipicu saat tombol **Scan Inbox** ditekan di Web UI.
  - **Integrasi Email/Notifikasi:** Pada email pengingat H-3 (`reminders.py`), tambahkan baris informasi singkat bila surat pelunasan Kertopaten telah otomatis dibuat beserta nama file dan lokasinya (mis. `Surat Pelunasan siap: sm-53 PELUNASAN PO.46.docx`).

---

## 6. Rancangan UI/UX (Perspektif Senior UI/UX Designer)

Desain antarmuka mengikuti bahasa visual **Finance & PO Workbench v3.0** (tipografi `Plus Jakarta Sans` + `JetBrains Mono` + `Newsreader`, palet hijau hutan `#102A23` & krem hangat `#F7F5F0`, hirarki informasi yang tenang dan bebas clutter).

### 6.1 Alur Pengalaman Pengguna (User Journey)
```
[H-3 Otomatis] -> Sistem buat sm-XX PELUNASAN PO.YY.docx di D:\PO\2026\Generate
                       |
                       +--> User terima email H-3 ("Surat Pelunasan sudah dibuat")
                       |
                       +--> Buka Web Workbench -> Lihat badge "Pelunasan Siap" di Daftar PO
                              |
                              +--> [Kasus Normal] Klik Unduh / buka langsung dari D:\PO\2026\Generate -> Cetak & Transfer -> Tandai Lunas
                              |
                              +--> [Kasus Ada Fee] Klik "Edit / Tambah Fee" -> Input Bulan & Nominal Fee -> Live Preview Terbilang & Net Transfer -> Klik "Regenerate (+ Fee)" -> File otomatis berganti jadi sm-XX PELUNASAN + Fee PO.YY.docx!
```

### 6.2 Titik Sentuh Antarmuka (UI Touchpoints)

1. **Tabel "Daftar PO" & "Prioritas Pembayaran Terdekat":**
   - Khusus baris `vendor == 'kertopaten'`, tambahkan **pill status pelunasan** ringkas di sebelah status pembayaran:
     - `Belum dibuat` (abu-abu lembut, untuk PO yang masih > H-3)
     - `📄 Pelunasan Siap` (hijau sage, bisa diklik untuk langsung mengunduh `.docx`)
     - `📄 Pelunasan + Fee` (biru/teal, menandakan sudah ada potongan fee)
     - `⚠ Perlu Update` (kuning amber, muncul bila `pay_date` di-reschedule setelah file dibuat)
2. **Detail Drawer PO (Panel Samping Kanan):**
   - Tambahkan kartu khusus **"Surat Pelunasan Kertopaten"** (hanya tampil untuk vendor Kertopaten):
     - Menampilkan Nomor Surat (`sm-53` / `53/TM/XII/2026`), Tanggal Surat (`pay_date`), Mode (`Biasa` / `+ Fee`), Ringkasan Nominal (`Total PO`, `Potongan Fee`, `Jumlah Ditransfer`), dan Lokasi File (`D:\PO\2026\Generate\...`).
     - Aksi utama:
       - Jika belum dibuat: tombol **"Buat Surat Pelunasan"** (opsional langsung buka modal untuk pilih Biasa atau + Fee).
       - Jika sudah dibuat: tombol **"⬇ Unduh .docx"** dan **"✎ Atur Fee / Regenerate"**.
3. **Modal "Editor Surat Pelunasan Kertopaten":**
   - **Segmented Control (2 Tab):** `Pelunasan Biasa (Rincian Item)` vs `Pelunasan + Fee (Potongan)`.
   - **Input Tanggal Bayar & Nomor Surat:** Otomatis terisi dari `pay_date` dan `next_seq` (atau `seq` lama jika sedang revisi), tetap bisa di-override bila ada kebutuhan khusus.
   - **Panel Potongan Fee (aktif saat mode `+ Fee`):**
     - Daftar baris dinamis: `[Periode/Bulan, mis. "September 2026"]` + `[Nominal Rp]` + tombol hapus baris, plus tombol **`+ Tambah Bulan Fee`**.
     - Validasi real-time: mencegah nominal <= 0 atau `Total Fee >= Total PO`.
   - **Live Summary Card (Sticky di bawah form):**
     - `Total PO` (monospace)
     - `- Total Potongan Fee` (merah lembut)
     - `= JUMLAH YG DITRANSFER` (tebal, ukuran besar)
     - Kotak **Preview Terbilang** italic agar user bisa langsung memverifikasi ejaan rupiah sebelum men-generate `.docx`.
4. **Halaman Pengaturan (`view-settings`):**
   - Seksi **Folder Output Dokumen**:
     - Input `Folder Output PO Meroke` -> default `D:\PO\2026\Meroke\Generate`
     - Input `Folder Output PO & Pelunasan Kertopaten` -> default `D:\PO\2026\Generate`
   - Seksi **Otomasi Surat Pelunasan (H-3)**:
     - Toggle Aktif/Nonaktif Auto-Generate H-3
     - Input `Lead Days` (default `3` hari sebelum tanggal bayar)
     - Tombol aksi cepat **"Jalankan Cek & Buat Pelunasan H-3 Sekarang"** (dry-run / eksekusi manual).

---

## 7. Arsitektur Teknis & Pemetaan File

| File | Jenis | Tanggung Jawab Perubahan |
|---|---|---|
| `config.toml` & `config.example.toml` | Modifikasi | Tambah `meroke_output_dir`, `kertopaten_output_dir`, dan blok `[settlement]`. |
| `po_reminder/templates/kertopaten_pelunasan_base.docx` | Baru | Template resmi Pelunasan Biasa (dari `sm-50`). |
| `po_reminder/templates/kertopaten_pelunasan_fee_base.docx` | Baru | Template resmi Pelunasan + Fee (dari `sm-48`). |
| `po_reminder/textutil.py` | Modifikasi | Tambah `terbilang_idr(amount)` + helper format tanggal pelunasan. |
| `po_reminder/ledger.py` | Modifikasi | Tambah tabel `settlement_documents`, CRUD settlement, update `peek_next_sequence` (shared counter), dan flag `needs_regenerate` saat `reschedule()`. |
| `po_reminder/settlement.py` | Baru | Modul inti: generator `.docx` (Biasa & + Fee), ekstraktor item fallback dari file PO legacy, `collect_due_settlements()`, dan `run_auto_settlements()`. |
| `po_reminder/po_generator.py` | Modifikasi | Pastikan `resolve_output_dir()` mendukung `{year}` opsional & normalisasi path Windows. |
| `po_reminder/service.py` | Modifikasi | Pastikan `is_generated_file` normalisasi case Windows agar aman saat output berada di dalam `inbox.dirs`. |
| `po_reminder/cli.py` & `run_daily.bat` | Modifikasi | Tambah subcommand `generate-settlements` dan sisipkan ke alur harian `run_daily.bat`. |
| `po_reminder/reminders.py` | Modifikasi | Tambahkan informasi status file pelunasan yang sudah siap pada email/pesan pengingat H-3. |
| `po_reminder/web_api.py` | Modifikasi | Tambah endpoint: `GET /api/settlements`, `POST /api/settlements/generate`, `POST /api/settlements/run-auto`, `GET /api/settlements/<id>/download`, serta update `/api/payments/detail` & `/api/settings`. |
| `po_reminder/web/index.html`, `app.js`, `styles.css` | Modifikasi | Tambah badge pelunasan di Daftar PO, kartu Pelunasan di Detail Drawer, Modal Editor Pelunasan + Fee, dan field folder output di Pengaturan. |
| `tests/test_settlement.py` | Baru | Unit test & integration test komprehensif. |

---

## 8. Rencana Pengujian & Verifikasi

1. **Unit Test `terbilang_idr`:** Menguji angka satuan, belasan, ratusan, ribuan, jutaan, ratusan juta, serta verifikasi eksak terhadap teks di `sm-48`, `sm-50`, `sm-43`, `sm-06`.
2. **Unit Test Generator `.docx` (Varian Biasa & + Fee):**
   - Verifikasi seluruh placeholder terganti bersih (tidak ada sisa data template `PO.44`/`PO.42`).
   - Verifikasi multi-row Fee (1 bulan, 2 bulan, 3 bulan) menghitung `fee_total` dan `net_transfer` dengan `Decimal` eksak.
   - Verifikasi validasi error bila `fee_total >= po_total`.
3. **Test Shared Sequence Counter & Cross-Year:**
   - PO dibuat (`sm-52`) -> Pelunasan dibuat (`sm-53`) -> PO berikutnya otomatis `sm-54`.
   - Revisi Pelunasan Biasa (`sm-53`) menjadi `+ Fee` -> tetap memakai `sm-53`, file lama terhapus/diganti, file baru terbentuk.
   - PO 2026 dengan `pay_date` Januari 2027 -> nomor surat pelunasan reset ke `01/TM/I/2027`.
4. **Test Trigger H-3 & Hari Libur:**
   - `pay_date` Senin -> terpicu Jumat (H-3).
   - `pay_date` `2027-01-04` (Senin) -> H-3 = `2027-01-01` (Libur) -> terpicu `2026-12-31` (Kamis).
   - Idempotensi: dijalankan 2x di hari yang sama hanya membuat 1 file.
5. **Test Integrasi Output Dir & Anti Double-Ingest:**
   - Generate PO Meroke -> tersimpan di `D:\PO\2026\Meroke\Generate`.
   - Generate PO & Pelunasan Kertopaten -> tersimpan di `D:\PO\2026\Generate`.
   - Jalankan `ingest` pada `D:\PO\2026` -> file PO yang baru di-generate maupun file pelunasan tidak terduplikasi atau masuk review queue.

---

## 9. Tahapan Implementasi (Milestones)

| Fase | Fokus Pekerjaan | Estimasi Kompleksitas |
|---|---|---|
| **Fase 1** | Migrasi konfigurasi output PO (`config.toml`, `po_generator.py`, `service.py`, Settings UI) & pengujian anti double-ingest | Kecil |
| **Fase 2** | Fondasi Pelunasan: siapkan 2 template `.docx`, `terbilang_idr()`, skema `settlement_documents`, & penyelarasan shared sequence `sm-XX` | Sedang |
| **Fase 3** | Engine `settlement.py`: generator Pelunasan Biasa (termasuk ekstraktor item fallback `.doc`/`.docx`), generator Pelunasan + Fee (multi-baris), & trigger otomatis H-3 (`cli.py`, `run_daily.bat`, notifikasi email) | Besar |
| **Fase 4** | Web API & UI/UX: endpoint `/api/settlements/*`, badge di Daftar PO, kartu Pelunasan di Detail Drawer, dan Modal Editor Pelunasan + Fee dengan live preview | Sedang |
| **Fase 5** | Pengujian otomatis (`pytest`), uji coba langsung pada data nyata (`sm-46` yang H-3 hari ini), dan dokumentasi | Kecil |

---

## 10. Poin Konfirmasi Sebelum Implementasi

Sebelum masuk ke tahap penulisan kode, ada **3 keputusan cepat** yang perlu dikonfirmasi:
1. **Lokasi File Pelunasan Kertopaten:** Apakah file hasil auto-generate Pelunasan Kertopaten disimpan di folder yang sama dengan PO Kertopaten (`D:\PO\2026\Generate`), atau di subfolder terpisah? *(Rencana di atas menyimpannya di `D:\PO\2026\Generate` sesuai pola folder Kertopaten eksisting.)*
2. **File PO Eksisting di `generated_po/`:** Saat ini ada 1 file (`PO MEROKE TGL 9 Desember 2026.xlsx`) di `generated_po/Meroke/2026/`. Apakah ingin dipindahkan sekalian ke `D:\PO\2026\Meroke\Generate`?
3. **Pengaturan Tahun pada Path:** Untuk tahun 2027 mendatang (sudah ada PO dengan `pay_date` Januari 2027), apakah path output ingin statis (`D:\PO\2026\Generate`) atau dinamis per tahun (`D:\PO\{year}\Generate` agar pelunasan Januari 2027 otomatis masuk ke `D:\PO\2027\Generate`)?
