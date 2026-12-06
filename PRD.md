# Product Requirements Document (PRD) & System Audit
# Sistem Otomatisasi & Pengingat Pembayaran PO (`po_reminder`)

| Metadata | Detail |
|---|---|
| **Nama Produk** | PO Payment Automation & Reminder System (`po_reminder` v2.0) |
| **Status Dokumen** | Final Draft — Audit & Rekomendasi Pengembangan Lanjutan |
| **Tanggal** | 7 Desember 2026 |
| **Penulis** | Senior Software Engineer & Principal UI/UX Designer |
| **Basis Audit** | Repository `automation-purchase` (commit `984e3e4`, 10 modul Python, 75 unit/integration tests) |

---

## 1. Executive Summary

Sistem `po_reminder` saat ini merupakan aplikasi CLI Python yang ringkas, terstruktur rapi, dan fungsional untuk membaca dokumen Purchase Order (`.xlsx`, `.docx`, `.doc`, `.pdf`), menghitung tanggal jatuh tempo berdasarkan termin vendor (Kertopaten H+45, Meroke H+30), menghindari akhir pekan/libur nasional serta bentrok pembayaran harian, lalu mengirimkan pengingat terjadwal (H-7, H-3, H-1, H-0, dan Overdue).

Namun, hasil audit menyeluruh dari sisi **Software Engineering** dan **UI/UX Design** menemukan:
1. **3 Bug Kritis & Risiko Data** yang berdampak langsung pada keandalan finansial (fitur `max_per_day > 1` rusak total di 3 lapis kode; kegagalan email tertutup oleh `ConsoleNotifier` sehingga tidak pernah di-retry; penghapusan PO saat update tidak atomik).
2. **Keterbatasan Skalabilitas & Parsing** (ketergantungan berat pada LibreOffice untuk `.doc`/formula XLSX, risiko tabrakan ID PO Meroke di hari yang sama, dan konfigurasi lokal/PII yang ter-commit di Git).
3. **Hambatan Adopsi UI/UX yang Tinggi** karena sistem 100% berbasis CLI tanpa antarmuka visual, tanpa kalender cashflow, tanpa antrean verifikasi manual (*Human-in-the-Loop*) untuk dokumen yang gagal/warning, serta notifikasi email yang masih berupa teks polos.

Dokumen ini menyajikan hasil audit objektif (kelebihan & kelemahan berbasis bukti kode) beserta **PRD pengembangan lanjutan bertahap (Phase 0 – Phase 3)** untuk mentransformasi sistem dari skrip CLI menjadi **Operational Finance Workbench** yang andal, aman, dan mudah digunakan oleh staf non-teknis.

---

## 2. Audit Sistem Saat Ini (As-Is Analysis)

### 2.1 Arsitektur Eksisting

```mermaid
flowchart LR
    A["Folder PO (inbox/, D:/PO)"] --> B["extract.py\n(openpyxl / docx / soffice / pdf)"]
    B --> C["service.py\n(Validasi & Orkestrasi)"]
    C --> D["scheduler.py\n(Pure Function Engine)"]
    D --> E["ledger.py\n(SQLite WAL)"]
    E --> F["reminders.py\n(Console / SMTP / Webhook)"]
    E --> G["report.py\n(CLI Table / CSV / XLSX)"]
```

### 2.2 Kelebihan Sistem (Strengths)

| Kategori | Temuan Positif | Bukti Kode |
|---|---|---|
| **Arsitektur Bersih & Modular** | Pemisahan tanggung jawab (*separation of concerns*) sangat baik: `extract.py` (I/O & parsing), `scheduler.py` (pure logic), `ledger.py` (persistence), `service.py` (orchestration), `reminders.py` (notification). | Seluruh `po_reminder/*.py` (~1.100 baris total, sangat mudah dibaca & dirawat) |
| **Pure-Function Scheduling Engine** | `scheduler.py` bebas I/O, deterministik (tidak tergantung urutan input), dan diuji dengan 500 fuzz batch acak + exhaustive weekend test 2026–2030. | `po_reminder/scheduler.py`, `tests/test_scheduler.py` |
| **Presisi Finansial** | Menggunakan `Decimal` untuk seluruh perhitungan nominal Rupiah (menghindari floating-point error). | `po_reminder/models.py`, `po_reminder/textutil.py` |
| **Validasi Silang (Cross-Check)** | Memverifikasi bahwa total PO sama dengan jumlah rincian item, memeriksa kecocokan nama hari vs tanggal, dan melindungi PO yang sudah `paid` agar tidak tertimpa diam-diam. | `po_reminder/extract.py:218-225`, `po_reminder/service.py:118-119` |
| **Idempotensi & Ketahanan Telat** | Pengingat idempoten per `(po_id, kind)`. Jika cron/Task Scheduler mati beberapa hari, hanya pengingat paling mendesak yang dikirim dan sisanya ditandai `superseded`. | `po_reminder/reminders.py:64-93` |
| **Graceful Degradation pada Laporan** | Jika file XLSX sedang dibuka di Microsoft Excel (`PermissionError`), sistem tidak crash dan tetap menyelesaikan pipeline. | `po_reminder/report.py:76-80` |
| **Minimal Dependencies** | Hanya membutuhkan 3 library runtime (`openpyxl`, `python-docx`, `tzdata`) dan memanfaatkan `tomllib`, `sqlite3`, `zoneinfo` bawaan Python 3.11+. | `requirements.txt` |

---

### 2.3 Kelemahan & Technical Debt (Engineering Audit)

#### A. Bug Kritis (Severity: CRITICAL — Wajib Diperbaiki Segera)

1. **Fitur `max_per_day > 1` Rusak di 3 Lapisan Sekaligus**
   - **Lapisan DB (`po_reminder/ledger.py:54-55`)**: Membuat `UNIQUE INDEX idx_payments_pay_date ON payments(pay_date)`. Saat `max_per_day = 2` diaktifkan di `config.toml` dan 2 PO jatuh di hari yang sama, `ledger.save(p)` **pasti crash** dengan `sqlite3.IntegrityError`. Bahkan `tests/test_ops.py:33-37` secara eksplisit menguji penolakan tanggal ganda, bertentangan langsung dengan `tests/test_scheduler.py:94-98`.
   - **Lapisan Query (`po_reminder/ledger.py:70-71`)**: `occupied_dates()` mengembalikan `set[date]`, bukan frekuensi jumlah PO per tanggal (`Counter[date]`).
   - **Lapisan Scheduler (`po_reminder/scheduler.py:69`)**: `taken = {d: 1 for d in occupied}` selalu menimpa hitungan menjadi `1` walau `occupied` berisi duplikat tanggal.

2. **False-Positive Pengiriman Notifikasi (Silent Email Failure)**
   - Di `config.toml:40-52`, `notifiers.console.enabled = true` aktif bersamaan dengan `notifiers.email.enabled = true`.
   - Di `po_reminder/reminders.py:197-211`, jika `EmailNotifier` gagal (mis. internet mati / SMTP error / App Password expired), `ConsoleNotifier` tetap sukses sehingga `ok = ["console"]`.
   - Karena `ok` tidak kosong, sistem **tetap mencatat pengingat sebagai terkirim (`record_sent`)**. Akibatnya, **email yang gagal tidak akan pernah dicoba ulang (no retry)** pada eksekusi berikutnya. Untuk transaksi ratusan juta rupiah, ini berisiko tinggi menyebabkan keterlambatan pembayaran.

3. **Update PO Tidak Atomik (Risiko Kehilangan Data)**
   - Di `po_reminder/service.py:121-123`, saat data PO berubah, sistem memanggil `ledger.delete(po.po_id)` terlebih dahulu sebelum `schedule()` dan `ledger.save(p)`. Jika `save()` gagal (mis. DB error/constraint), data PO lama beserta riwayat reminder-nya hilang permanen.

#### B. Kelemahan Fungsional, Parsing & Keamanan (Severity: HIGH / MEDIUM)

| # | Area | Kelemahan & Dampak | Lokasi Kode |
|---|---|---|---|
| 4 | **Ekstraksi Total Ganda** | Jika dokumen memiliki dua baris berlabel "Total" (mis. `Subtotal = Rp ...` dan `Grand Total = Rp ...`, atau `Total PPN`), kode menjumlahkan keduanya (`sum(totals)`), menyebabkan nilai salah atau gagal validasi. | `po_reminder/extract.py:205-209` |
| 5 | **Parsing Angka & Tanggal Terbatas** | `parse_idr()` gagal memproses angka desimal bertanda ribuan (mis. `1.234.567,50` atau `1,234,567.50`). `find_dates()` hanya mengenali `DD Bulan YYYY`, tidak mengenali `DD/MM/YYYY` atau `DD-MM-YYYY`. | `po_reminder/textutil.py:22, 39-49` |
| 6 | **Tabrakan ID PO Meroke** | Karena dokumen Meroke tidak punya nomor PO, ID dibuat `MEROKE-YYYYMMDD`. Dua PO Meroke di tanggal yang sama akan ditolak sebagai duplikat. | `po_reminder/extract.py:251` |
| 7 | **Resource Leak & Subprocess Tanpa Guard** | `_xlsx_rows()` membuka workbook 2 kali tanpa `.close()` (risiko file lock di Windows). `pdftotext` & `tesseract` dipanggil tanpa `timeout` dan tanpa validasi `returncode`. `Ledger` tidak memiliki `.close()` / context manager. | `po_reminder/extract.py:72-74, 133, 148`, `po_reminder/ledger.py:34` |
| 8 | **Kebocoran PII & Konfigurasi Mesin di Git** | `config.toml` yang ter-commit berisi email pribadi (`railanzalali56@gmail.com`) dan path lokal Windows (`D:/PO/2026/...`). | `config.toml:10, 51-52` |
| 9 | **Keterbatasan Kanal Notifikasi** | `EmailNotifier` hanya mendukung `SMTP_SSL` (port 465), belum mendukung `STARTTLS` (port 587). `WebhookNotifier` tidak mendukung custom HTTP headers (mis. `Authorization: Bearer ...` untuk WhatsApp API/Fonnte/Slack). | `po_reminder/reminders.py:147, 162` |
| 10 | **Blind Spot Pemindaian Folder** | Jika direktori di `[inbox] dirs` tidak ada (mis. drive belum mount/typo), `p.rglob("*")` diam-diam menghasilkan kosong tanpa peringatan. Filter `ignore` hanya mengecek nama file, bukan nama folder (folder `arsip/` di dalam direktori scan berisiko ikut terbaca). | `po_reminder/service.py:43-50` |
| 11 | **Keterbatasan Test Portability** | Saat `pytest` dijalankan pada environment tanpa LibreOffice & Poppler, **16 dari 75 tes gagal** karena tidak ada `pytest.mark.skipif` atau pemisahan unit vs integration tests. | `tests/test_extract_and_pipeline.py`, `tests/test_inbox.py` |
| 12 | **Inkonsistensi Dokumentasi & Minor Bug** | `report.py:67` memotong sen dengan `int()`. `cli.py:33` selalu membaca `.env` di CWD, bukan relatif ke `--config`. `TUTORIAL.md` memiliki typo ("sobbing" di baris 131) dan ketidakcocokan penjelasan argumen `run_daily.bat`. | `report.py:67`, `cli.py:33`, `TUTORIAL.md:131, 335` |

---

### 2.4 Audit UI/UX (Heuristic Evaluation — Nielsen's 10 Heuristics)

| Prinsip UX | Skor (1–5) | Evaluasi Kondisi Saat Ini |
|---|---|---|
| **Visibility of System Status** | 2/5 | User tidak bisa melihat ringkasan jatuh tempo, status cron terakhir, atau kesehatan kanal notifikasi tanpa membuka terminal / membaca file `logs/run_daily.log`. |
| **Match Between System & Real World** | 2/5 | Staf finance/purchasing terbiasa dengan kalender, tabel visual, dan tombol aksi — bukan perintah CLI (`python -m po_reminder mark-paid "46/TM/X/2026"`) dan sintaks TOML. |
| **Error Prevention & Recovery** | 2/5 | Jika parsing PO gagal (mis. format PDF meleset atau total beda), PO hanya dicetak ke `stderr`. Tidak ada antarmuka untuk mengoreksi field yang salah dan menyetujuinya (*Human-in-the-Loop*). |
| **Recognition Rather Than Recall** | 1/5 | User harus mengingat atau menyalin-tempel nomor PO persis (termasuk garis miring/kapitalisasi) untuk `mark-paid`, `mark-unpaid`, atau `cancel`. |
| **Aesthetic & Scannable Output** | 2/5 | Email pengingat berbentuk plain-text tanpa hierarki visual, warna urgensi, atau total nominal agregat. File XLSX belum memiliki *conditional formatting*, filter otomatis, atau ringkasan per vendor. |
| **Workflow Completeness** | 2/5 | Dokumen **pelunasan / bukti transfer** saat ini justru diabaikan (`ignore = ["pelunasan"]`), padahal dalam alur AP (*Accounts Payable*) bukti bayar adalah penutup siklus PO. |

---

## 3. Visi Produk & Tujuan Pengembangan (v2.0)

### 3.1 Product Vision
Menjadikan `po_reminder` sebagai **Self-Hosted Accounts Payable & PO Payment Workbench** yang ringan (tetap dapat berjalan lokal di PC kantor atau server internal tanpa biaya cloud mahal), dengan akurasi data 100%, nol pengingat terlewat, dan pengalaman pengguna yang intuitif bagi tim Finance, Purchasing, dan Pemilik Bisnis.

### 3.2 Goals & Non-Goals
- **Goals:**
  1. Memperbaiki seluruh bug kritis agar sistem aman untuk transaksi bernilai besar.
  2. Menyediakan **Web Dashboard modern** (lokal/intranet) agar operasional harian tidak lagi bergantung pada CLI.
  3. Menghadirkan alur **Human-in-the-Loop (HITL)** untuk dokumen yang gagal/warning (termasuk PDF/OCR).
  4. Meningkatkan kualitas notifikasi menjadi **HTML Email responsif** & **Interactive Bot (Telegram/WhatsApp)**.
  5. Melengkapi siklus pembayaran dengan **bukti pelunasan, catatan referensi bank, dan proyeksi arus kas (cashflow)**.
- **Non-Goals (di luar scope v2.0):**
  - Tidak membangun sistem ERP/Akuntansi penuh (General Ledger, Jurnal Umum, Pajak e-Faktur).
  - Tidak melakukan transfer bank otomatis (*auto-disbursement*) langsung ke API bank.

---

## 4. Target Personas & User Journeys

### 4.1 Personas

| Persona | Peran | Pain Points Saat Ini | Kebutuhan Utama |
|---|---|---|---|
| **Sari (Admin Finance / AP)** | Menjadwalkan bayar, memproses transfer, menandai lunas | Takut salah ketik CLI, repot cek file Excel tiap hari, sulit melacak PO yang gagal terbaca | Dashboard kalender, 1-klik "Tandai Lunas" + upload bukti transfer, antrean review dokumen gagal |
| **Budi (Admin Purchasing)** | Membuat & menyimpan PO ke folder vendor | PO format berubah/salah ketik hari tidak langsung ketahuan sebelum hari-H | Drag-and-drop upload PO dengan feedback validasi instan (hijau/kuning/merah) |
| **Pak Hendra (Owner / Approver)** | Menyetujui & memantau arus kas keluar | Email teks polos sulit dibaca di HP; tidak tahu total uang keluar minggu depan | Ringkasan email HTML & pesan WA/Telegram yang rapi + grafik proyeksi kas keluar 30 hari |

### 4.2 User Journey: As-Is vs To-Be

**Alur Penanganan PO Baru & Pelunasan:**
- **As-Is:** Simpan file ke folder → tunggu `run_daily.bat` jam 08:00 → jika gagal, buka `logs/run_daily.log` → perbaiki file manual → jalankan CLI `ingest` → terima email plain-text → transfer bank → buka CMD ketik `python -m po_reminder mark-paid "..."`.
- **To-Be:** File otomatis terdeteksi (atau *drag-and-drop* di Web UI) → PO valid langsung masuk Kalender → PO dengan warning/error masuk tab **"Perlu Review"** untuk koreksi 15 detik → terima ringkasan HTML Email / Telegram pagi hari → klik tombol **"Tandai Lunas"** (di Web atau Bot), isi No. Referensi & lampirkan bukti transfer → status berubah *Paid* dan tercatat di Audit Log.

---

## 5. Kebutuhan Fungsional (Functional Requirements)

Prioritas menggunakan metode **MoSCoW** (*P0 = Must-Have / Blocker, P1 = High, P2 = Medium, P3 = Nice-to-Have*).

### 5.1 P0 — Stabilisasi Engine & Perbaikan Bug Kritis (Foundation)

| ID | Fitur / Perbaikan | Spesifikasi Teknis & Acceptance Criteria |
|---|---|---|
| **FR-01** | **Perbaikan `max_per_day > 1` End-to-End** | Hapus `UNIQUE INDEX idx_payments_pay_date` pada `ledger.py` (ganti dengan index non-unik `idx_payments_pay_date_lookup`). Ubah `occupied_dates()` mengembalikan `Counter[date]` (hanya menghitung status `scheduled` atau opsional sesuai config). Perbaiki `scheduler.py:69` menggunakan `Counter(occupied)`. Tambah integration test end-to-end `max_per_day = 2` dengan SQLite. |
| **FR-02** | **Perbaikan Retry & Delivery Tracking per Kanal** | Pisahkan status pengiriman per kanal (`console` adalah diagnostic logger, **bukan** delivery channel yang menandai reminder lunas dikirim bila `email`/`webhook` aktif). Simpan status per `(po_id, kind, channel)` sehingga jika Email gagal dan Telegram sukses, hanya Email yang di-retry pada run berikutnya. |
| **FR-03** | **Transaksi Atomik saat Update PO** | Bungkus proses update/reschedule PO dalam satu transaksi SQLite (`UPDATE` + reset reminder atomik) agar data PO lama tidak hilang bila penyimpanan gagal. |
| **FR-04** | **Hardening Parser & Ekstraktor** | 1) Tutup workbook `openpyxl` secara eksplisit (`try/finally`).<br>2) Tambah `timeout=60` & cek `returncode` pada `pdftotext`, `pdftoppm`, `tesseract`.<br>3) Perbaiki logika multiple "Total" (ambil `Grand Total` / baris total terakhir dan validasi terhadap item, bukan menjumlahkan `Subtotal + Total`).<br>4) Perluas `parse_idr()` mendukung desimal bertanda ribuan (`1.234.567,50`) dan `find_dates()` mendukung `DD/MM/YYYY` & `DD-MM-YYYY`.<br>5) Tangani PO Meroke ganda di tanggal sama dengan suffix urutan/hash isi (`MEROKE-20261105-2`) + warning verifikasi. |
| **FR-05** | **Konfigurasi Aman & Portable** | Pisahkan `config.example.toml` (template di Git) dan `config.toml` (di-`.gitignore`). Resolve `.env` relatif terhadap lokasi `config.toml`. Tambahkan warning log jika direktori di `[inbox] dirs` tidak ditemukan. Tambahkan filter `ignore_dirs = ["arsip", ".git"]`. |
| **FR-06** | **SMTP STARTTLS & Custom Webhook Headers** | Dukung `use_tls = true` (STARTTLS port 587) selain `SMTP_SSL` (465). Dukung `headers` (dengan resolusi env var seperti `Authorization: Bearer ${PO_WA_TOKEN}`) pada `WebhookNotifier`. |

---

### 5.2 P1 — Web Dashboard & Human-in-the-Loop (HITL) Workbench

| ID | Fitur | Spesifikasi Fungsional |
|---|---|---|
| **FR-07** | **Executive Overview Dashboard** | Menampilkan 4 KPI utama: (1) **Terlambat (Overdue)** — jumlah PO & total Rp, (2) **Jatuh Tempo 7 Hari Ke Depan**, (3) **Total Kewajiban Bulan Ini**, (4) **Perlu Review (Error/Warning)**. Dilengkapi grafik **Proyeksi Cashflow 30 Hari** (bar chart harian/mingguan) dan daftar "Aksi Cepat Hari Ini". |
| **FR-08** | **Interactive Payment Calendar** | Tampilan kalender bulanan & mingguan menampilkan setiap PO pada tanggal bayarnya dengan indikator warna vendor & status. Menampilkan tooltip alasan penyesuaian (akhir pekan/libur/bentrok). Mendukung **Manual Reschedule** (geser tanggal bayar dengan alasan tercatat di audit log dan validasi hari libur). |
| **FR-09** | **PO Inbox & HITL Review Queue** | Fitur *drag-and-drop* upload file PO langsung di browser + tombol "Scan Folder Sekarang". PO yang gagal parse atau memiliki warning (mis. nama hari tidak cocok, hasil OCR, total beda) masuk ke **Review Queue**. User dapat melihat teks/preview dokumen berdampingan dengan form ekstraksi, mengoreksi nilai/tanggal/vendor, lalu klik **"Simpan & Jadwalkan"**. |
| **FR-10** | **PO Ledger & One-Click Settlement** | Tabel lengkap dengan pencarian instan (No. PO, Vendor, Nama File), filter (Status, Vendor, Rentang Tanggal), dan sorting. Tombol **"Tandai Lunas"** membuka modal untuk mengisi: Tanggal Bayar Aktual, Metode/Rekening Bank, Nomor Referensi Transfer, Catatan, dan **Upload Bukti Pelunasan (PDF/JPG/PNG)**. |
| **FR-11** | **Settings & Master Data UI** | Antarmuka web untuk mengelola `config.toml` tanpa edit teks manual: (1) Master Vendor (nama, `payment_days`, `keywords`, info rekening bank vendor untuk mempermudah transfer), (2) Kalender Hari Libur Nasional (tambah/hapus + fitur import JSON/ICS libur Indonesia), (3) Aturan Jadwal (`max_per_day`, `lead_days`), (4) Konfigurasi Notifikasi + tombol **"Kirim Tes Sekarang"**. |

---

### 5.3 P2 — Rich Notifications, Pelaporan & Bot Interaktif

| ID | Fitur | Spesifikasi Fungsional |
|---|---|---|
| **FR-12** | **HTML Email Template Responsif** | Mengganti email plain-text dengan *multipart* (`text/plain` fallback + `text/html`). Menampilkan header ringkas, badge warna status (`OVERDUE` merah, `HARI INI` kuning/oranye, `H-3/H-7` biru), tabel PO dengan angka rata kanan, **Subtotal & Grand Total kas keluar**, serta tombol CTA menuju halaman detail PO di Web Dashboard. |
| **FR-13** | **Interactive Bot (Telegram / WhatsApp)** | Selain kirim notifikasi satu arah, dukung webhook interaktif (khususnya Telegram Bot yang gratis & stabil) dengan perintah `/today`, `/overdue`, `/week`, dan inline button **"Tandai Lunas"** dengan konfirmasi 2 langkah. |
| **FR-14** | **Enhanced Excel Report (Multi-Sheet)** | Tingkatkan `report.py` menjadi 3 sheet: (1) **Jadwal Pembayaran** (dengan AutoFilter, conditional formatting warna status, tanpa pemotongan desimal), (2) **Ringkasan per Vendor** (total terjadwal, lunas, overdue), (3) **Proyeksi Cashflow Bulanan**. |
| **FR-15** | **Auto-Link Dokumen Pelunasan** | Alih-alih sekadar mengabaikan file berpola `pelunasan`, sediakan opsi pencocokan otomatis (berdasarkan No. PO/Vendor) sebagai *suggested attachment* di UI agar staf tinggal klik "Konfirmasi Lunas & Lampirkan". |

---

### 5.4 P3 — Intelligence, Multi-User & Skalabilitas

| ID | Fitur | Spesifikasi Fungsional |
|---|---|---|
| **FR-16** | **Smart Extraction Fallback (AI/LLM Optional)** | Untuk dokumen PDF scan/layout non-standar yang gagal diekstrak oleh regex, sediakan opsi fallback ke Vision/LLM API (opt-in, dengan preview wajib di HITL Review Queue sebelum disimpan). |
| **FR-17** | **Multi-User Auth & Role-Based Access (RBAC)** | Login sederhana (local auth) dengan 3 peran: `Admin` (full access + settings), `Finance` (mark paid, reschedule, review), `Viewer/Owner` (read-only dashboard & reports). Semua perubahan dicatat di tabel `audit_logs`. |
| **FR-18** | **Automated Backup & Health Monitoring** | Backup otomatis database SQLite (`sqlite3 .backup` API) harian ke folder `backups/` dengan retensi 30 hari, serta notifikasi peringatan sistem (*dead-man's switch* / health alert) jika cron job gagal berjalan. |

---

## 6. Spesifikasi Desain UI/UX

### 6.1 Information Architecture (Sitemap Web App)

```
PO Reminder Workbench
├── Dashboard (/)                  → KPI Cards, Cashflow Chart, Urgent List, System Health
├── Jadwal & Kalender (/calendar)  → Month/Week Calendar View, Slot Capacity, Reschedule Modal
├── Daftar PO (/orders)            → Searchable Table, Status Tabs, Detail Drawer, Mark Paid Modal
├── Inbox & Review (/inbox)        → Drag-and-Drop Upload, Scan Trigger, HITL Review Queue (Badge Count)
├── Laporan (/reports)             → Export XLSX/CSV, Cashflow Summary per Vendor/Bulan
└── Pengaturan (/settings)         → Vendor Master, Hari Libur, Jadwal & Notifikasi, Audit Log
```

### 6.2 Design System & Visual Guidelines

1. **Prinsip Estetika:** *Clean Financial Utility* — kepadatan informasi seimbang, kontras tinggi untuk keterbacaan angka, ruang putih cukup agar staf finance tidak lelah menatap tabel sepanjang hari.
2. **Tipografi & Format Angka:**
   - Font UI: `Inter` atau `Plus Jakarta Sans` (jelas untuk bahasa Indonesia).
   - **Wajib `font-variant-numeric: tabular-nums`** pada seluruh kolom nominal Rupiah dan tanggal agar digit sejajar vertikal.
   - Format tampilan uang konsisten: `Rp 347.040.000` (format lokal Indonesia dengan titik sebagai pemisah ribuan).
3. **Semantic Color Tokens:**

| Status / Arti | Warna Utama | Background Badge | Penggunaan |
|---|---|---|---|
| **Overdue / Error** | `#DC2626` (Red 600) | `#FEF2F2` | PO melewati tanggal bayar, ekstraksi gagal |
| **Due Today / Warning** | `#D97706` (Amber 600) | `#FFFBEB` | Jatuh tempo hari ini, peringatan hari tidak cocok |
| **Scheduled / Info** | `#2563EB` (Blue 600) | `#EFF6FF` | Terjadwal normal, info penyesuaian tanggal |
| **Paid / Success** | `#059669` (Emerald 600) | `#ECFDF5` | Pembayaran lunas, kanal notifikasi sehat |
| **Neutral / Surface** | `#0F172A` (Slate 900) | `#F8FAFC` | Teks utama, latar aplikasi, border `#E2E8F0` |

4. **Layout Wireframe — Layar HITL Review Queue (Split-Pane):**
```
┌─────────────────────────────────────────────────────────────────────────┐
│ PO Reminder  |  Dashboard  Kalender  Daftar PO  [Inbox & Review (2)]    │
├────────────────────────────────────┬────────────────────────────────────┤
│ PREVIEW DOKUMEN / TEKS EKSTRAKSI   │ FORM VERIFIKASI & KOREKSI          │
│ File: sm-46_PO_KERTOPATEN.pdf      │                                    │
│ Status: ⚠ Warning (Hari tdk cocok) │ Vendor       : [ Kertopaten    v ] │
│ ---------------------------------- │ No. PO       : [ 46/TM/X/2026    ] │
│ Nomor PO. : 46/TM/X/2026           │ Tgl Ambil    : [ 2026-11-02   📅 ] │
│ Rencana diambil Hari Rabu,         │ Total (Rp)   : [ 205.675.000     ] │
│ Tgl 02 November 2026               │                                    │
│ ...                                │ ℹ Estimasi Tgl Bayar:              │
│ JUMLAH = Rp 205.675.000,-          │   Kamis, 17 Desember 2026 (H+45)   │
│                                    │                                    │
│                                    │ [ Tolak / Abaikan ] [ Simpan PO ]  │
└────────────────────────────────────┴────────────────────────────────────┘
```

---

## 7. Arsitektur Teknis & Evolusi Data Model

### 7.1 Rekomendasi Tech Stack (Tetap Ringan & Self-Hosted)
- **Core Engine:** Pertahankan package `po_reminder` Python yang sudah solid sebagai *domain layer* bersama (dipakai oleh CLI, Scheduler, maupun Web API).
- **Backend API:** **FastAPI** + `uvicorn` (ringan, async, validasi Pydantic, dokumentasi OpenAPI otomatis, native Python sehingga langsung memanggil `po_reminder.service` tanpa duplikasi logika).
- **Frontend UI:** **React + TypeScript + Vite + Tailwind CSS** (di-build menjadi static assets yang langsung di-serve oleh FastAPI dalam **satu proses / satu port** `http://localhost:8000`, sehingga deployment di PC kantor tetap semudah klik 1 skrip).
- **Database:** **SQLite (WAL mode)** untuk skala single-office (sangat cukup hingga ratusan ribu PO), dengan migrasi skema terstruktur (tabel `schema_migrations` atau Alembic).
- **Packaging:** Tambah `pyproject.toml` + `Dockerfile` (opsional, sudah mencakup LibreOffice & Poppler untuk konsistensi CI/server).

### 7.2 Evolusi Skema Database (v2.0)

```mermaid
erDiagram
    VENDORS ||--o{ PAYMENTS : has
    PAYMENTS ||--o{ REMINDERS : triggers
    PAYMENTS ||--o{ ATTACHMENTS : stores
    PAYMENTS ||--o{ AUDIT_LOGS : tracks

    VENDORS {
        string id PK
        string name
        int payment_days
        json keywords
        string bank_name
        string bank_account
        string bank_holder
    }

    PAYMENTS {
        string po_id PK
        string vendor FK
        string source_file
        string source_hash
        string total
        date pickup_date
        date raw_due
        date pay_date
        json adjustments
        string status "needs_review|scheduled|paid|cancelled"
        string paid_at
        string payment_ref
        string payment_method
        string notes
        datetime created_at
        datetime updated_at
    }

    REMINDERS {
        int id PK
        string po_id FK
        string kind
        string channel "email|webhook|telegram"
        string status "sent|failed|superseded"
        string error_message
        datetime sent_at
    }

    ATTACHMENTS {
        int id PK
        string po_id FK
        string kind "po_source|payment_proof"
        string file_path
        datetime uploaded_at
    }

    AUDIT_LOGS {
        int id PK
        string entity_id
        string action
        string actor
        json payload
        datetime created_at
    }
```

### 7.3 REST API Endpoints Utama (FastAPI)
- `GET /api/dashboard/summary` — KPI cards, cashflow 30 hari, health status.
- `GET /api/payments` — List PO (filter: `status`, `vendor`, `from`, `to`, `q`).
- `POST /api/payments/ingest` — Upload file(s) atau trigger scan folder inbox.
- `PATCH /api/payments/{po_id}` — Koreksi data HITL / manual reschedule.
- `POST /api/payments/{po_id}/mark-paid` — Tandai lunas + upload bukti transfer (multipart).
- `POST /api/payments/{po_id}/mark-unpaid` — Batalkan status lunas.
- `POST /api/reminders/run` — Trigger dry-run atau kirim manual.
- `GET/PUT /api/settings` — Baca/ubah konfigurasi vendor, hari libur, notifikasi.
- `POST /api/settings/test-notifier` — Uji koneksi email/webhook dari UI.

---

## 8. Non-Functional Requirements (NFR)

1. **Reliability & Idempotency:** Zero duplicate notifications; kegagalan satu kanal wajib di-retry secara independen tanpa terblokir oleh kanal log lokal.
2. **Data Integrity:** Seluruh mutasi multi-tabel (update PO, mark paid + attachment + audit log) berjalan dalam transaksi ACID. Backup SQLite harian otomatis.
3. **Security:** Tidak ada kredensial/PII di Git; `.env` terpisah; sanitasi nama file upload (*path traversal protection*); validasi tipe & ukuran file maksimal (mis. 20 MB); bind default ke `127.0.0.1` kecuali diaktifkan mode LAN dengan autentikasi.
4. **Performance:** Parsing batch 50 file `.xlsx`/`.docx` < 5 detik; respons API dashboard < 200 ms.
5. **Testability & CI:** Pisahkan `@pytest.mark.integration` (membutuhkan LibreOffice/Poppler) dengan `skipif` yang jelas sehingga unit test selalu 100% hijau di mesin mana pun. Tambahkan GitHub Actions CI + `ruff` linter.

---

## 9. Roadmap Implementasi Bertahap

| Fase | Target Waktu | Fokus Utama | Deliverables Kunci |
|---|---|---|---|
| **Phase 0: Critical Fixes & Hardening** | Minggu 1 | Stabilitas & Keamanan | Perbaikan `max_per_day`, delivery tracking per kanal, transaksi atomik, hardening parser, pemisahan `config.example.toml`, `pyproject.toml` & perbaikan test markers. |
| **Phase 1: API & Core Web Dashboard** | Minggu 2–3 | Transformasi UX | FastAPI backend, Executive Dashboard, Daftar PO + filter, One-Click Mark Paid (+ bukti bayar), HITL Review Queue & Upload. |
| **Phase 2: Calendar, Rich Notif & Settings UI** | Minggu 4–5 | Kelengkapan Operasional | Interactive Calendar + manual reschedule, HTML Email template, Settings UI (Vendor, Libur, Notifier Test), Enhanced Multi-Sheet XLSX Report. |
| **Phase 3: Bot, Reconciliation & Scale** | Minggu 6+ | Otomatisasi Lanjutan | Telegram/WA Interactive Bot, Auto-link dokumen pelunasan, RBAC/Multi-user + Audit Log, Automated SQLite Backup & Health Alert. |

---

## 10. Metrik Keberhasilan (Success Metrics / KPIs)

| Metrik | Baseline (v1.0) | Target (v2.0) |
|---|---|---|
| **Zero Missed Payments** (keterlambatan akibat gagal kirim email) | Berisiko (silent fail via console) | **0 kejadian / 100% delivery retry** |
| **Waktu Penyelesaian PO Gagal/Warning** | 5–10 menit (cek log + edit file + CLI) | **< 30 detik** via HITL Review UI |
| **Waktu Pencatatan Pelunasan (`mark-paid`)** | 1–2 menit (buka terminal + salin PO ID) | **< 10 detik** (1-klik + bukti transfer) |
| **Adopsi Staf Non-Teknis** | Bergantung pada operator teknis | **100% mandiri** oleh staf Finance/Admin |
| **Test Pass Rate di Mesin Baru (tanpa LibreOffice)** | 78.6% (59/75 pass) | **100% unit tests pass** + integration terisolasi |

---

## 11. Risiko & Mitigasi

| Risiko | Dampak | Mitigasi |
|---|---|---|
| Format dokumen PO vendor berubah drastis | Ekstraksi gagal massal | Antrean HITL Review UI + notifikasi admin saat ada PO gagal parse; sediakan template baku untuk vendor. |
| Ketergantungan LibreOffice di Windows untuk `.doc` | Gagal baca file `.doc` lama | Sediakan panduan migrasi ke `.docx`, deteksi health check di Dashboard ("LibreOffice: Terpasang / Tidak Ditemukan"), dan opsi Docker. |
| Database SQLite corrupt / PC kantor rusak | Kehilangan histori pembayaran | Backup otomatis harian via SQLite Online Backup API + opsi sinkronisasi folder backup ke Google Drive/OneDrive. |
| User lupa menjalankan web server saat PC restart | Dashboard tidak bisa diakses | Sediakan skrip auto-start Windows (Task Scheduler / Windows Service) yang menjalankan Web Server + Daily Scheduler secara bersamaan. |
