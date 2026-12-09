# Product Requirements Document (PRD)
# Integrasi Photo-to-PO Automation & Katalog Harga (`po_reminder` v3.0)

| Metadata | Detail |
|---|---|
| **Nama Modul** | Photo-to-PO Generator & Product Catalog (`po_reminder` v3.0) |
| **Status Dokumen** | Approved — Siap Implementasi |
| **Tanggal** | 9 Desember 2026 |
| **Penulis** | Senior Software Engineer & UI/UX Designer |
| **Sistem Induk** | `automation-purchase` / `po_reminder` v2.0 (lihat [PRD.md](file:///d:/Railan/apl/automation-purchase/PRD.md)) |
| **Sumber Referensi** | [tableconvert.csv](file:///c:/Users/USER/Downloads/tableconvert.csv), [Po Meroke.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Meroke.jpeg), [Po Kertopaten.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Kertopaten.jpeg), [PO MEROKE TGL 5 Desember 2026.xlsx](file:///d:/Railan/apl/automation-purchase/bahan/Meroke/PO%20MEROKE%20TGL%205%20Desember%202026.xlsx), [sm-49 PO KERTOPATEN.docx](file:///d:/Railan/apl/automation-purchase/bahan/Kertopaten/sm-49%20PO%20KERTOPATEN.docx) |

---

## 1. Executive Summary

Saat ini `po_reminder` v2.0 telah berfungsi sebagai **Web Workbench & Payment Scheduler** untuk membaca dokumen PO yang sudah jadi (`.xlsx`, `.docx`, `.doc`, `.pdf`), menghitung tanggal jatuh tempo (Kertopaten H+45, Meroke H+30), dan mengirimkan pengingat pembayaran. Namun, proses **hulu (pembuatan dokumen PO itu sendiri)** masih dilakukan sepenuhnya secara manual:

1. Direktur menulis daftar pesanan barang di selembar kertas dengan tulisan tangan.
2. Staf purchasing memfoto / menerima foto catatan tersebut (sering kali via WhatsApp).
3. Staf mencari harga satu per satu dari daftar harga (*pricelist*) Meroke / Kertopaten, menghitung konversi dus → kg → ton, mengetik ulang ke template Excel (Meroke) atau Word (Kertopaten), mengatur nomor surat & tanggal pengambilan, lalu menyimpan file agar dipindai sistem pengingat pembayaran.

**Solusi v3.0 (Photo-to-PO Integration)** menutup celah hulu-ke-hilir ini dalam satu aplikasi web yang sama:
- Staf cukup **foto langsung dari kamera HP/laptop**, **upload gambar**, atau **paste langsung (`Ctrl+V`) dari WhatsApp Web**.
- Sistem membaca tulisan tangan menggunakan **Pluggable Free OCR Engine (Rp 0 biaya)**, mencocokkan item dengan **Master Katalog & Alias Produk**, dan menghitung otomatis konversi dus/kg/ton serta nominal Rupiah.
- Staf melakukan verifikasi singkat pada **Split-Pane Verification Workbench** (foto dapat di-zoom/putar di kiri, tabel item & logistik editable di kanan).
- Sekali klik **"Buat PO & Jadwalkan"**, sistem:
  1. Men-generate file resmi **`.xlsx` (Meroke)** atau **`.docx` (Kertopaten)** yang identik dengan format standar perusahaan.
  2. Menyimpan file ke folder output/vendor lokal sekaligus menyediakan tombol **Unduh Langsung**.
  3. **Mendaftarkan PO secara otomatis ke `Ledger` + `Scheduler` (`po_reminder`)** lengkap dengan lampiran foto asli dan dokumen PO yang dihasilkan.

---

## 2. Analisis Mendalam Sistem Eksisting & Domain Data

### 2.1 Arsitektur Eksisting (`po_reminder` v2.0)

| Komponen | Implementasi Saat Ini | Implikasi Integrasi v3.0 |
|---|---|---|
| **Web Server & API** | Python stdlib `ThreadingHTTPServer` di [web_api.py](file:///d:/Railan/apl/automation-purchase/po_reminder/web_api.py) (zero heavy framework) | Endpoint Photo-to-PO & Katalog ditambahkan langsung di `web_api.py` (delegasi ke modul baru `catalog.py`, `photo_ocr.py`, `po_generator.py`) tanpa mengubah arsitektur deployment 1-proses. |
| **Frontend UI** | Vanilla HTML/CSS/JS di [index.html](file:///d:/Railan/apl/automation-purchase/po_reminder/web/index.html), [app.js](file:///d:/Railan/apl/automation-purchase/po_reminder/web/app.js), [styles.css](file:///d:/Railan/apl/automation-purchase/po_reminder/web/styles.css) | Tambah view baru `Buat PO (Foto)` & tab `Katalog Harga` memakai design tokens eksisting (Newsreader, Plus Jakarta Sans, JetBrains Mono, palet emerald/canvas). |
| **Database** | SQLite WAL di [ledger.py](file:///d:/Railan/apl/automation-purchase/po_reminder/ledger.py) (`payments`, `reminders`, `attachments`, `review_queue`, `audit_logs`) | Tambah 4 tabel baru (`products`, `po_documents`, `po_line_items`, `po_sequences`) dalam database SQLite yang sama dengan migrasi otomatis idempoten. |
| **Extractor & Scheduler** | [extract.py](file:///d:/Railan/apl/automation-purchase/po_reminder/extract.py) + [scheduler.py](file:///d:/Railan/apl/automation-purchase/po_reminder/scheduler.py) | **Temuan kritis**: `extract.py` membaca `.xlsx` dengan `data_only=True`; file `.xlsx` buatan `openpyxl` tidak memiliki *cached formula values* tanpa LibreOffice. Dengan mendaftarkan `Payment` **langsung dari generator PO ke `Ledger`**, sistem menjamin 100% akurasi nominal tanpa perlu re-parse atau ketergantungan LibreOffice. |

### 2.2 Analisis Sampel Foto Catatan Direktur vs Pricelist vs Output PO

#### A. Kasus 1 — Vendor Meroke
**Foto sumber:** [Po Meroke.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Meroke.jpeg)

| Baris Tulisan Tangan di Foto | Interpretasi Sistem | Mapping ke Katalog (`tableconvert.csv`) | Konversi Berat | Harga/Kg (Rp) | Nama Cetak di PO `.xlsx` |
|---|---|---|---|---:|---|
| `Grower 25kg = 3.000kg` | 3.000 kg = 3 Ton | `Mutiara Grower NPK 15-09-20+TE` (`@25 Kg/Zak`) | 3.000 kg (3 Ton) | 17.050 | `GROWER @ 25 Kg` |
| `Kalinitra @ 1kg = 25 dus` | 25 Dus (`@24x1 Kg/Dus`) | `MerokeKalintra/KNO3` (`@24x1 Kg/Dus`) *(perhatikan ejaan: Kalinitra vs Kalintra)* | 25 × 24 = 600 kg | 37.000 | `Meroke Kalinitra @ 1 Kg` |
| `Provit maxi = 30 dus` | 30 Dus (`@24x500 Gr/Dus`) | `Provit Vitai` *(typo CSV untuk Provit Maxi)* | 30 × 12 = 360 kg | 42.000 | `Provit Maxi` |
| `Mutiara 16.16.16. 50kg = 12.000` | Tanpa satuan → 12.000 kg = 12 Ton | `Mutiara NPK 16-16-16` (`@50 Kg/Zak`) | 12.000 kg (12 Ton) | 16.550 | `MUTIARA 16.16.16 @ 50 Kg` |
| `Vitaflex = 5 dus` | 5 Dus (`@24x500 Gr/Dus`) | `MerokeVitaflex` (`@24x500 Gr/Dus`) | 5 × 12 = 60 kg | 170.000 | `Vitaflex` |
| `FE - EDTA = 10 dus` | 10 Dus (`@24x500 Gr/Dus`) | `Merokemikro (FE 13% EDTA)` (`@24x500 Gr/Dus`) | 10 × 12 = 120 kg | 130.000 | `FE - EDTA` |

#### B. Kasus 2 — Vendor Kertopaten
**Foto sumber:** [Po Kertopaten.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Kertopaten.jpeg)

| Baris Tulisan Tangan di Foto | Interpretasi Sistem | Mapping ke Katalog (`tableconvert.csv`) | Konversi Berat | Harga/Kg (Rp) | Info Stok | Nama Cetak di PO `.docx` |
|---|---|---|---|---:|---|---|
| `Tawon 16. @ 1kg = 5000` | 5.000 kg = 5 Ton | `NPK16BIRU-1` | 5.000 kg (5 Ton) | 16.800 | `READY JKT` | `TAWON 16.16.16 @ 1 Kg` |
| `Tawon @ 5kg = 10.000` | Mewarisi konteks "Tawon 16" dari baris atas → 10 Ton | `NPK16BIRU-5` | 10.000 kg (10 Ton) | 16.300 | `READY JKT` | `TAWON 16.16.16 @ 5 Kg` |
| `Kamagsul @ 1kg = 25 dus` | 25 Dus × 20 kg/dus = 0,5 Ton *(perlu konfirmasi isi dus)* | `KAMAGSUL FOLIAR-1` | 500 kg (0,5 Ton) | 26.000 | `KONFIRMASI` | `Kamagsul @ 1 Kg x 25 Dus` |
| `Ksp @ 50kg = 10.000` | 10.000 kg = 10 Ton (Gudang Cibitung → harga JKT) | `KSP-50 (JAKARTA)` | 10.000 kg (10 Ton) | 3.650 | `READY JKT` | `KSP @ 50 Kg` |

### 2.3 Anomali Data pada `tableconvert.csv` (Wajib Dibersihkan Saat Seeding Katalog)

Hasil audit terhadap 118 baris [tableconvert.csv](file:///c:/Users/USER/Downloads/tableconvert.csv) (42 item Kertopaten per 1 Nov 2026, 62 baris Meroke per 5 Okt 2026):

| # | Temuan Anomali | Detail di CSV | Penanganan yang Diusulkan |
|---|---|---|---|
| 1 | **Typo Nama Produk** | Baris 115: `Provit Vitai` (Rp 42.000), sedangkan di PO Meroke ([Nov](file:///d:/Railan/apl/automation-purchase/tests/fixtures/PO_MEROKE_TGL_5_November_2026.xlsx) & [Des](file:///d:/Railan/apl/automation-purchase/bahan/Meroke/PO%20MEROKE%20TGL%205%20Desember%202026.xlsx)) disebut `Provit Maxi` (Rp 42.000). | Simpan nama utama `Provit Maxi`, masukkan `Provit Vitai` sebagai alias agar tetap terdeteksi. |
| 2 | **Duplikat Baris Identik** | Baris 66–67 (`Mutiara Grower @24x1 Kg/Dus`), baris 99–100 (`MerokeVitaflex @25 Kg/Zak`), baris 117–118 (`MerokeFitoflex @25 gr/sachet`). | Deduplikasi otomatis saat import awal katalog. |
| 3 | **Dua Harga Berbeda untuk Item Sama** | Baris 74–75: `MerokeMOP/KCL (Halus) EX Uzbekistan @50 Kg/Zak` tercantum Rp 9.000 dan Rp 9.400. | Simpan keduanya dengan label varian/catatan (mis. Varian A Rp 9.000 & Varian B Rp 9.400) atau konfirmasi harga aktif sebelum go-live. |
| 4 | **Dugaan Typo Satuan** | Baris 116: `MerokeFitoflex @2,5 kg/sachet` Rp 2.000 (sangat mungkin `2,5 gr/sachet`). | Tandai dengan flag review di Katalog agar admin dapat mengoreksi lewat UI. |
| 5 | **Multi-Gudang KSP-50** | Kertopaten memiliki `KSP-50 (SURABAYA)` Rp 3.500 dan `KSP-50 (JAKARTA)` Rp 3.650. | Pemetaan otomatis berdasarkan dropdown **Gudang Pengambilan** (`CIBITUNG` → pilih harga `JAKARTA`; `SURABAYA` → pilih harga `SURABAYA`). |
| 6 | **Tidak Ada Berat/Dus di Tabel Kertopaten** | Kolom Kertopaten hanya berisi `Nama Produk | Harga | Info`. Dari [sm-47](file:///d:/Railan/apl/automation-purchase/inbox/sm-47%20PO%20KERTOPATEN.docx) & [sm-49](file:///d:/Railan/apl/automation-purchase/bahan/Kertopaten/sm-49%20PO%20KERTOPATEN.docx), `1 Dus = 20 Kg` (`25 Dus = 0,5 Ton`, `50 Dus = 1 Ton`). | Set default `kg_per_dus = 20` untuk produk dus Kertopaten, dengan field `kg_per_dus` dapat diubah per produk di Master Katalog maupun di layar verifikasi PO. |

### 2.4 Karakteristik Kritis Foto & Tantangan OCR Gratis

Dari inspeksi visual [Po Meroke.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Meroke.jpeg) dan [Po Kertopaten.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Kertopaten.jpeg):
- Tulisan menggunakan **pulpen hitam kursif/semi-kursif** dengan ukuran besar dan tata letak cukup rapi (1 item per baris, pemisah `=`).
- Kertas yang digunakan adalah **kertas bekas cetak** sehingga terdapat **bayangan teks tabel/kop di sisi belakang (*bleed-through*)** yang samar.
- Ada binder clip hitam di bagian atas kertas.
- Tidak ada nama vendor, tanggal pengambilan, nomor PO, atau data sopir di dalam foto — seluruh metadata ini harus dilengkapi dengan **nilai default cerdas** di form verifikasi.

---

## 3. Visi Produk, Scope & Non-Goals

### 3.1 Product Vision
Mengubah alur *"Foto Catatan Direktur → PO Resmi → Jadwal Pembayaran"* dari pekerjaan manual 15–20 menit yang rawan salah hitung menjadi **proses terpandu di bawah 60 detik** dengan **biaya operasional Rp 0 (OCR gratis)** dan **nol kesalahan perhitungan**.

### 3.2 In-Scope (v3.0)
1. **Input Foto Fleksibel**: Ambil foto langsung lewat kamera HP/laptop, unggah file gambar (`.jpg`, `.jpeg`, `.png`, `.webp`), atau tempel langsung dari clipboard (`Ctrl+V` dari WhatsApp Web).
2. **Pluggable Free OCR Engine (Rp 0)**: Mendukung mode offline lokal dan mode free-tier cloud (dapat dipilih di Pengaturan) dengan preprocessing citra otomatis (penghapusan bayangan kertas bekas & pemotongan area teks).
3. **Smart Product Matching & Kalkulator Otomatis**: Auto-deteksi vendor (Meroke vs Kertopaten), pencocokan nama produk/alias, pewarisan konteks baris (`Tawon 16` → `Tawon @ 5kg`), konversi dus/kg/ton, dan peringatan stok (`KONFIRMASI`).
4. **Split-Pane Verification Workbench**: Pratinjau foto (zoom, pan, rotate) berdampingan dengan tabel item editable, autofill logistik (sopir, plat mobil, gudang), auto-increment nomor PO Kertopaten (reset tiap awal tahun), dan simulasi tanggal jatuh tempo pembayaran live.
5. **Layout-Faithful Document Generator**:
   - **Meroke** → `.xlsx` identik dengan [PO MEROKE TGL 5 Desember 2026.xlsx](file:///d:/Railan/apl/automation-purchase/bahan/Meroke/PO%20MEROKE%20TGL%205%20Desember%202026.xlsx) lengkap dengan formula Excel aktif.
   - **Kertopaten** → `.docx` identik dengan [sm-49 PO KERTOPATEN.docx](file:///d:/Railan/apl/automation-purchase/bahan/Kertopaten/sm-49%20PO%20KERTOPATEN.docx) dengan penomoran otomatis `{seq}/TM/{Romawi}/{YYYY}` (reset ke `1` setiap 1 Januari).
6. **Penyimpanan Lokal + Integrasi Otomatis `po_reminder`**: Simpan file ke folder output/vendor lokal + tombol download langsung + otomatis membuat jadwal bayar di `Ledger` & melampirkan foto sumber + file PO ke tabel `attachments`.
7. **Manajemen Master Katalog & Alias Produk**: Import awal dari `tableconvert.csv` + antarmuka CRUD ringan di Web UI agar staf dapat memperbarui harga saat pricelist vendor berubah.

### 3.3 Non-Goals (Di Luar Scope v3.0)
- Pengiriman otomatis file PO ke WhatsApp/Email supplier tanpa review manusia (user tetap mengunduh dan mengirim manual demi kontrol bisnis).
- Pembacaan foto multi-halaman atau penggabungan 2 vendor berbeda dalam 1 foto catatan (1 foto = 1 PO untuk 1 vendor).
- Sistem manajemen stok gudang (*inventory control*) atau pembuatan faktur penjualan keluar.

---

## 4. User Flow End-to-End

```mermaid
flowchart TD
    A["Staf buka menu 'Buat PO (Foto)'<br/>(Desktop / HP via Wi-Fi Kantor)"] --> B{"Cara Input Foto"}
    B -->|"HP / Tablet"| B1["Ambil Foto Langsung (Kamera)"]
    B -->|"Desktop / HP"| B2["Upload File / Drag & Drop"]
    B -->|"Desktop (WA Web)"| B3["Paste Clipboard (Ctrl+V)"]
    B1 & B2 & B3 --> C["Kompresi Client-Side & Preprocessing Citra<br/>(Hilangkan bayangan kertas bekas, auto-orient)"]
    C --> D["Free OCR Engine<br/>(RapidOCR Lokal / Ollama Lokal / Gemini Free Tier)"]
    D --> E["Smart Parser & Catalog Matcher<br/>• Deteksi Vendor (Meroke/Kertopaten)<br/>• Match Alias Produk & Harga<br/>• Konversi Dus -> Kg -> Ton"]
    E --> F["Split-Pane Verification Workbench<br/>Kiri: Foto (Zoom/Rotate) | Kanan: Tabel Item + Logistik + Estimasi Tgl Bayar"]
    F -->|"Edit/Tambah/Hapus Item jika perlu"| F
    F -->|"Klik 'Buat PO & Jadwalkan'"| G["Document Generator"]
    G -->|"Meroke"| G1["Generate .xlsx<br/>(PO MEROKE TGL ...xlsx)"]
    G -->|"Kertopaten"| G2["Generate .docx + Increment Seq<br/>(sm-XX PO KERTOPATEN.docx)"]
    G1 & G2 --> H["Simpan ke Folder Output Vendor Lokal<br/>+ Lampirkan Foto & File PO di Attachments"]
    H --> I["Auto-Schedule ke po_reminder Ledger<br/>(H+30 Meroke / H+45 Kertopaten, hindari libur & bentrok)"]
    I --> J["Kartu Sukses: Download File + Ringkasan Jadwal Bayar"]
```

---

## 5. Arsitektur Free OCR Pipeline (Zero-Cost Strategy)

> [!IMPORTANT]
> **Realitas Teknis Tulisan Tangan & Strategi Rp 0:**
> Foto catatan direktur menggunakan tulisan tangan kursif di atas kertas bekas tembus pandang. Engine OCR klasik berbasis teks cetak (Tesseract/EasyOCR/RapidOCR) memiliki akurasi ~50–75% pada tulisan tangan kursif, sedangkan model Vision multimodal memiliki akurasi ~92–99%. Agar sistem tetap **100% gratis (Rp 0)** sekaligus **tetap bisa jalan tanpa API berbayar maupun offline**, arsitektur dirancang modular (*pluggable*) dengan 3 pilihan engine gratis.

### 5.1 Tiga Pilihan Engine OCR Gratis (Dapat Dipilih di Pengaturan)

| Engine ID | Biaya | Internet? | Estimasi Akurasi Tulisan Tangan | Kebutuhan Sistem | Rekomendasi Penggunaan |
|---|---|---|---|---|---|
| **`rapidocr_local`** *(Built-in Offline Fallback)* | **Rp 0** | Tidak (100% Offline) | ~55–75% *(sangat terbantu fuzzy matcher katalog)* | Python + `rapidocr-onnxruntime` + `Pillow` (ringan, CPU biasa) | Default instan tanpa setup tambahan; cocok sebagai fallback offline jika tidak ada internet/GPU. |
| **`ollama_local`** *(Best 100% Offline)* | **Rp 0** | Tidak (100% Offline) | **~90–95%** | Aplikasi gratis [Ollama](https://ollama.com) + model `qwen2.5vl:3b` (~2,5 GB) di PC RAM ≥ 8 GB | Terbaik jika seluruh data wajib 100% lokal di PC kantor tanpa menyentuh cloud. |
| **`gemini_free`** *(Best Accuracy, Free Tier)* | **Rp 0** *(Free Tier AI Studio)* | Ya | **~96–99%** | API Key gratis Google AI Studio di `.env` (`PO_GEMINI_API_KEY`); tanpa SDK berat (cukup HTTP `urllib.request`) | Paling akurat & paling cepat (~2–3 detik) untuk tulisan tangan miring/kursif tanpa membebani CPU PC kantor. |
| **`ocrspace_free`** *(Opsional)* | **Rp 0** *(25.000 req/bulan)* | Ya | ~70–85% (Engine 2) | API Key gratis di `.env` (`PO_OCRSPACE_API_KEY`) | Alternatif cloud OCR ringan berbasis HTTP biasa. |

### 5.2 Pipeline Pemrosesan Citra & Matching (Berlaku untuk Semua Engine)

1. **Image Preprocessing (`photo_ocr.py`)**:
   - Auto-rotasi berdasarkan EXIF orientation (mencegah foto HP masuk miring 90°).
   - Resize sisi terpanjang maksimal `1600px` untuk kecepatan dan efisiensi memori.
   - Untuk engine non-LLM (`rapidocr_local` / `ocrspace_free`): lakukan **bleed-through suppression** (konversi grayscale + estimasi background lokal + contrast stretching) sehingga tulisan samar di balik kertas bekas menjadi putih bersih sementara tinta pulpen hitam tetap tajam.
2. **Structured Line Extraction**:
   - Jika menggunakan `gemini_free` / `ollama_local`: kirim foto + ringkasan daftar produk katalog (nama + kemasan) dalam prompt terstruktur agar model langsung mengembalikan JSON array: `[{raw_line, vendor_hint, product_query, pack_size_hint, qty, unit}]`.
   - Jika menggunakan `rapidocr_local` / `ocrspace_free`: kelompokkan bounding box kata menjadi baris berdasarkan koordinat Y, lalu parse pola `<nama produk> [@ <kemasan>] [=|:|-] <qty> [kg|ton|dus]`.
3. **Domain-Specific Post-Processor & Fuzzy Matcher**:
   - **Auto-Detect Vendor**: hitung kecocokan seluruh baris terhadap katalog Meroke vs Kertopaten. Pilih vendor dengan skor tertinggi (jika seri/ragu, tampilkan badge *"Periksa Vendor"*).
   - **Context Carry-Over**: jika baris ke-`i` hanya menyebut prefix generik (mis. `Tawon @ 5kg`) dan baris `i-1` menyebut varian spesifik (`Tawon 16. @ 1kg`), sistem otomatis mewarisi varian `16` → `TAWON 16.16.16 @ 5 Kg`.
   - **Smart Unit Inference**:
     - Satuan tertulis `dus` / `dos` / `box` / `krt` → `unit = "dus"`.
     - Satuan tertulis `ton` / `t` → `unit = "ton"`.
     - Satuan tertulis `kg` atau **tidak tertulis** dengan nilai `≥ 100` (mis. `= 12.000`, `= 5000`, `= 10.000`) → `unit = "kg"` (dikonversi ke Ton saat ditampilkan pada baris non-dus).
     - Nilai `< 100` tanpa satuan pada produk ber-kemasan dus-only (mis. `Vitaflex = 5`, `FE - EDTA = 10`) → `unit = "dus"`.
   - **Fuzzy Matching + Alias Dictionary**: gabungkan pencocokan token + `difflib.SequenceMatcher` + aturan pencocokan angka kemasan (`@ 1kg`, `25kg`, `50kg`).
   - **Confidence Score per Baris**:
     - **Hijau (≥ 85%)**: produk & kemasan cocok pasti.
     - **Kuning (60–84%)**: kemungkinan cocok, disarankan cek cepat (mis. ejaan mirip atau kemasan ditebak).
     - **Merah (< 60%)**: tidak cocok katalog — user wajib memilih produk dari dropdown sebelum generate.

---

## 6. Spesifikasi Kebutuhan Fungsional (Functional Requirements)

Prioritas menggunakan **MoSCoW** (`P0` = Wajib untuk rilis awal v3.0, `P1` = Penting setelah core jalan, `P2` = Peningkatan lanjutan).

### 6.1 P0 — Capture, OCR & Verifikasi (Core Photo-to-PO)

| ID | Fitur | Spesifikasi & Acceptance Criteria |
|---|---|---|
| **FR-301** | **Multi-Modal Photo Input** | Halaman `Buat PO (Foto)` mendukung 3 cara input: (1) tombol **Kamera Langsung** (`accept="image/*" capture="environment"` untuk HP/tablet), (2) **Drag-and-Drop / Pilih File** (`.jpg`, `.jpeg`, `.png`, `.webp`, maks 15 MB), (3) **Paste Clipboard (`Ctrl+V`)** langsung di halaman. Kompresi client-side via HTML5 Canvas sebelum upload. |
| **FR-302** | **Pluggable Free OCR Extraction** | Endpoint `POST /api/po-photo/parse` menjalankan engine OCR aktif dari `config.toml` (`rapidocr_local`, `ollama_local`, `gemini_free`, atau `ocrspace_free`), mengembalikan `vendor_guess`, daftar `items` yang sudah dicocokkan ke katalog lengkap dengan `confidence`, `raw_ocr_line`, `unit_price`, dan `stock_info`. Jika OCR gagal/offline, user tetap dapat langsung mengisi item di layar yang sama dengan foto tetap terbuka di panel kiri (*graceful fallback*). |
| **FR-303** | **Split-Pane Verification Workbench** | Panel kiri menampilkan foto catatan dengan kontrol **Zoom In/Out**, **Reset**, dan **Rotate 90°** (serta pan/drag saat di-zoom). Panel kanan menampilkan: (1) Selector Vendor (`Meroke` / `Kertopaten`), (2) Metadata Header PO (Tanggal PO, Tanggal Ambil + nama hari otomatis, Nomor PO untuk Kertopaten, Gudang, Supir, No. Mobil), (3) Tabel Line-Items editable (autocomplete produk, qty, satuan `Ton`/`Kg`/`Dus`, konversi `Kg/Dus`, harga satuan editable, subtotal live), (4) Ringkasan **Total Berat**, **Grand Total (Rp)**, dan **Simulasi Tanggal Bayar** (memakai `scheduler.py` secara live). |
| **FR-304** | **Validasi Sebelum Generate** | Tombol **"Buat PO & Jadwalkan"** hanya aktif jika: minimal 1 item valid, semua item memiliki `qty > 0` dan `unit_price > 0`, `pickup_date` terisi, dan (untuk Kertopaten) Nomor PO tidak kosong & belum terpakai di `Ledger`. Tampilkan peringatan non-blocking (kuning) jika ada item berstatus `KONFIRMASI` atau jika `pickup_date` jatuh pada hari Minggu/libur. |

### 6.2 P0 — Layout-Faithful Document Generator

| ID | Fitur | Spesifikasi & Acceptance Criteria |
|---|---|---|
| **FR-305** | **Generator PO Meroke (`.xlsx`)** | Menghasilkan file Excel memakai `openpyxl` yang mengikuti layout [PO MEROKE TGL 5 Desember 2026.xlsx](file:///d:/Railan/apl/automation-purchase/bahan/Meroke/PO%20MEROKE%20TGL%205%20Desember%202026.xlsx):<br>• Header `B1:Q1`: `PO. TOKO TANI MAKMUR - BANDUNG` (Calibri 16pt Bold), orientasi Landscape A4.<br>• Item Zak/Ton (diletakkan di bagian atas, mengikuti pola dokumen asli): `A=qty_ton` (numerik, format `#,##0.##`), `C="Ton"`, `H=nama_cetak`, `K="@ Rp"`, `L=harga_kg` (`#,##0`), `M=",-"`, `P="= Rp"`, `Q="=A{r}*1000*L{r}"` (`#,##0`), `R=",-"`.<br>• Item Dus (diletakkan setelah item Ton): `A=qty_dus`, `B="Dus"`, `C=" /"`, `E="=A{r}*{kg_per_dus}"`, `F="Kg"`, `H=nama_cetak`, `K="@ Rp"`, `L=harga_kg`, `M=",-"`, `P="= Rp"`, `Q="=E{r}*L{r}"`, `R=",-"`.<br>• Baris Total (border bawah pada baris item terakhir): `A="Total "`, `B="=SUM(...)"` (total berat dalam Kg), `F="Kg"`, `L="Jumlah"`, `P="= Rp"`, `Q="=SUM(Q4:Q{last})"`, `R=",-"`.<br>• Footer logistik (2 baris kosong di bawah Total): `** Diambil : {Hari}, {D} {Bulan} {YYYY}` (kiri) & `Bandung, {DD} {Bulan} {YYYY}` (kanan); `** Supir : {supir}`; `** No Mobil : {no_mobil}`.<br>• Nama file: `PO MEROKE TGL {D} {Bulan} {YYYY}.xlsx` (tambah ` (2)` jika sudah ada file di hari sama). |
| **FR-306** | **Generator PO Kertopaten (`.docx`)** | Menghasilkan file Word berbasis template struktur [sm-49 PO KERTOPATEN.docx](file:///d:/Railan/apl/automation-purchase/bahan/Kertopaten/sm-49%20PO%20KERTOPATEN.docx) (ukuran Letter `21.59×27.94 cm`, margin `top=2.50 / bottom=2.54 / left=1.25 / right=0.84 cm`, font `Arial`, tab stops identik):<br>• Header surat: `Nomor PO. : {seq}/TM/{Romawi}/{YYYY}`, tanggal kanan `{DD} {Bulan} {YY}`, `Perihal : Pengambilan Barang`, tujuan `BPK. HERMAWAN SUTANTIO` / `PT. Kertopaten Kencana` / `Jl. Ambengan No. 20` / `SURABAYA`.<br>• Body Table: salam pembuka, tujuan kirim `Kios Tani Makmur – Jl. Kopo No. 316 Bandung`, baris item dengan format kolom rapi (`{ton} Ton | {nama} @ {kemasan} [x {dus} Dus] | @ Rp {harga},- | = Rp {subtotal},-`), baris `JUMLAH` (`{total_ton} Ton` + `= Rp {grand_total},-`).<br>• Footer surat: `Pengambilan : Gudang {gudang}. Rencana diambil Hari {Hari}, Tgl {DD} {Bulan} {YYYY}.`, `Angkutan diatur {angkutan}. Nomer Mobil : {no_mobil}. Nama Sopir : {supir}.`, penutup & tanda tangan `(Buddy Setiawan )` / `DIREKTUR`.<br>• Nama file: `sm-{seq} PO KERTOPATEN.docx`. |
| **FR-307** | **Auto-Increment Nomor PO Kertopaten (Reset Tahunan)** | Sistem menyimpan counter terakhir per `(vendor="kertopaten", year)` pada tabel `po_sequences`. Saat membuka form Kertopaten pada tahun `YYYY`, sistem otomatis menyarankan `last_seq + 1` (jika tahun baru belum ada entri → mulai dari `1`, mis. `01/TM/I/2027` & `sm-01 PO KERTOPATEN.docx`; untuk tahun 2026 di-seed dari nomor maksimum yang sudah ada di `payments`, mis. `49` → saran berikutnya `50`). Counter hanya dinaikkan saat PO benar-benar di-generate. User tetap bisa mengedit nomor manual jika perlu. |

### 6.3 P0 — Penyimpanan Lokal & Integrasi Otomatis `po_reminder`

| ID | Fitur | Spesifikasi & Acceptance Criteria |
|---|---|---|
| **FR-308** | **Simpan ke Folder Output Lokal & Download Langsung** | File hasil generate disimpan otomatis ke direktori terkonfigurasi di `config.toml` (`[po_generator] output_dir`, default `generated_po/{vendor}/{YYYY}/`, dapat diarahkan ke folder vendor di `D:/PO/2026/Meroke` atau `D:/PO/2026/Kertopaten`). Response API menyertakan `download_url` (`GET /api/po-documents/{id}/download`) agar user langsung mengunduh file `.xlsx`/`.docx` dari browser. |
| **FR-309** | **Auto-Schedule ke `po_reminder` Ledger** | Dalam satu transaksi atomik saat generate PO:<br>1. Bentuk objek `PurchaseOrder(po_id, vendor, grand_total, pickup_date, source_file)` — menggunakan `Decimal` eksak hasil penjumlahan item.<br>2. Untuk Meroke: `po_id = MEROKE-{YYYYMMDD}` (jika sudah ada di hari sama → `MEROKE-{YYYYMMDD}-2`, dst., sekaligus memperbaiki celah tabrakan ID pada PRD v2.0).<br>3. Jalankan `scheduler.schedule()` dengan aturan `payment_days`, `holidays`, dan `max_per_day` yang aktif.<br>4. Simpan ke `payments`, simpan rincian header & item ke `po_documents` & `po_line_items`.<br>5. Simpan foto asli (`kind="po_photo"`) dan file PO hasil generate (`kind="po_source"`) ke tabel `attachments` agar dapat dilihat kembali dari Detail Drawer di halaman **Daftar PO**.<br>6. Catat jejak ke `audit_logs` (`action="po_generated_from_photo"`).<br>7. Perbarui laporan terjadwal (`write_reports`) agar Excel/CSV laporan langsung sinkron. |
| **FR-310** | **Anti-Duplikasi dengan Folder Scan Inbox** | Jika user mengarahkan `output_dir` ke dalam folder yang juga dipindai `[inbox] dirs`, `po_id`, `total`, dan `pickup_date` pada file `.docx` Kertopaten akan persis sama dengan record di `Ledger`, sehingga scan harian mengenalinya sebagai `unchanged` tanpa membuat duplikat. Untuk `.xlsx` Meroke yang tidak memiliki cached formula, `extract.py` atau `service.py` akan mengecek apakah nama file sudah tercatat sebagai `generated_file_path` di `po_documents` untuk menghindari error re-parse LibreOffice. |

### 6.4 P1 — Master Katalog Harga, Alias & Preset Logistik

| ID | Fitur | Spesifikasi & Acceptance Criteria |
|---|---|---|
| **FR-311** | **Master Katalog Produk & Seed dari `tableconvert.csv`** | Saat inisialisasi pertama (atau lewat tombol *"Import CSV Pricelist"*), sistem memuat seluruh produk Meroke & Kertopaten dari [tableconvert.csv](file:///c:/Users/USER/Downloads/tableconvert.csv) ke tabel `products` lengkap dengan daftar **alias tulisan tangan** (mis. `tawon 16` → `NPK16BIRU`, `kalinitra` → `MerokeKalintra/KNO3`, `provit maxi` → `Provit Maxi`, `fe edta` → `Merokemikro (FE 13% EDTA)`). |
| **FR-312** | **Manajemen Katalog Harga di Web UI** | Sediakan tab/halaman **Katalog Produk** (filter vendor + pencarian instan) agar staf dapat: (1) mengedit harga per kg saat ada kenaikan harga terbaru dari Meroke/Kertopaten, (2) menambah/mengedit alias singkatan yang biasa ditulis direktur, (3) menambah produk baru, (4) mengatur berat per dus (`kg_per_dus`) dan info stok (`READY JKT` / `KONFIRMASI`). |
| **FR-313** | **Preset Armada & Pengirim (Default Cerdas)** | Di `config.toml` (`[po_generator]`), simpan nilai default yang dapat diubah lewat Pengaturan: `default_driver = "Surya"`, `default_vehicle = "D-8401-ED"`, `default_warehouse = "CIBITUNG"`, `default_transport = "SENDIRI"`, daftar preset sopir/mobil (dropdown cepat + input bebas), serta teks kop/penerima & penanda tangan (`Buddy Setiawan / DIREKTUR`). |

### 6.5 P2 — Riwayat PO & Re-Generate

| ID | Fitur | Spesifikasi & Acceptance Criteria |
|---|---|---|
| **FR-314** | **Riwayat PO Buatan Foto & Edit/Re-Generate** | Tampilkan daftar PO yang pernah dibuat dari foto (lengkap dengan thumbnail foto asli, tanggal, vendor, total, tombol **Unduh Ulang** & **Edit / Revisi PO**). Jika PO yang belum `paid` direvisi, sistem men-generate ulang file dan memperbarui `Ledger` secara atomik via `replace_payment_atomic()`. |

---

## 7. Spesifikasi Desain UI/UX

### 7.1 Navigasi & Penempatan di Workbench Eksisting

Menambahkan 1 item menu baru di sidebar [index.html](file:///d:/Railan/apl/automation-purchase/po_reminder/web/index.html) (tepat di bawah `Ringkasan` atau di atas `Daftar PO` karena menjadi titik masuk utama pembuatan PO) serta tombol cepat di Topbar:

```
Sidebar PO Reminder Workbench v3.0
├── ◈ Ringkasan            (Dashboard KPI & Cashflow)
├── 📷 Buat PO (Foto)       ← BARU: Capture / Upload / Paste -> Verify -> Generate
├── ◫ Kalender Bayar       (Kalender Jadwal Pembayaran)
├── ▤ Daftar PO            (Ledger + Detail Drawer kini juga tampilkan Foto & Item PO)
├── ⇪ Inbox & Review       (Upload PO Jadi & HITL Review)
├── ⎙ Laporan & Notif      (Export XLSX/CSV & Email Preview)
└── ⚙ Pengaturan & Katalog ← DIPERLUAS: Tab Pengaturan Jadwal | Katalog Harga | OCR & Template | Audit
```

Topbar action: tambah tombol utama **`📷 PO dari Foto`** di sebelah `+ Input PO`.

### 7.2 Wireframe — Layar `Buat PO (Foto)`

#### Tahap 1: Capture / Upload State (Ringkas & Ramah HP maupun Desktop)
```
┌────────────────────────────────────────────────────────────────────────────┐
│ Buat PO dari Foto Catatan Direktur                   [Engine: Gemini Free] │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│   ┌────────────────────────────────────────────────────────────────────┐   │
│   │                         📷  /  ⇪                                   │   │
│   │   Ambil Foto Catatan, Seret Gambar, atau Tekan Ctrl+V (dari WA)    │   │
│   │                                                                    │   │
│   │    [ 📷 Buka Kamera ]   [ 📁 Pilih File Foto ]   [ ⌨ Paste WA ]    │   │
│   │                                                                    │   │
│   │   Vendor: (●) Deteksi Otomatis   ( ) Meroke   ( ) Kertopaten       │   │
│   └────────────────────────────────────────────────────────────────────┘   │
│                                                                            │
│   Riwayat Terakhir Dibuat dari Foto:                                       │
│   • sm-50 PO KERTOPATEN.docx | 09 Des 2026 | Rp 296.500.000 | [⬇ Unduh]   │
│   • PO MEROKE TGL 5 Desember 2026.xlsx | Rp 347.040.000     | [⬇ Unduh]   │
└────────────────────────────────────────────────────────────────────────────┘
```

#### Tahap 2: Split-Pane Verification Workbench (Desktop: 42% Kiri / 58% Kanan; Mobile: Stack Atas-Bawah)
```
┌──────────────────────────────────┬───────────────────────────────────────────────┐
│ FOTO CATATAN ASLI                │ VERIFIKASI & DETAIL PO                        │
│ [−] 100% [+] [↻ Putar] [↺ Reset] │ Vendor: [ Meroke (Terdeteksi 98%) v ]         │
│ ┌──────────────────────────────┐ │                                               │
│ │  Grower 25kg = 3.000kg       │ │ Tgl PO     : [ 2026-12-09 ]  Tgl Ambil: [2026-12-10] (Kamis)
│ │  Kalinitra @ 1kg = 25 dus    │ │ Supir      : [ Surya      ]  No. Mobil: [D-8401-ED ]
│ │  Provit maxi = 30 dus        │ │ (Jika Kertopaten: No. PO [50/TM/XII/2026] | Gudang [CIBITUNG])
│ │  Mutiara 16.16.16.50kg=12000 │ ├───────────────────────────────────────────────┤
│ │  Vitaflex = 5 dus            │ │ DAFTAR BARANG (6 item)         [+ Tambah Baris]
│ │  FE - EDTA = 10 dus          │ │ # │ Produk (Katalog)  │ Qty  │ Sat │ Kg    │ Harga/Kg │ Subtotal    │
│ │                              │ │ 1 │ ● GROWER @ 25 Kg  │ 3    │ Ton │ 3.000 │ 17.050   │ 51.150.000 ✕│
│ │                              │ │ 2 │ ● Kalinitra @ 1Kg │ 25   │ Dus │   600 │ 37.000   │ 22.200.000 ✕│
│ │                              │ │ 3 │ ◐ Provit Maxi     │ 30   │ Dus │   360 │ 42.000   │ 15.120.000 ✕│
│ │                              │ │ 4 │ ● MUTIARA 16 @50K │ 12   │ Ton │12.000 │ 16.550   │198.600.000 ✕│
│ │                              │ │ 5 │ ● Vitaflex        │ 5    │ Dus │    60 │170.000   │ 10.200.000 ✕│
│ │                              │ │ 6 │ ● FE - EDTA       │ 10   │ Dus │   120 │130.000   │ 15.600.000 ✕│
│ └──────────────────────────────┘ ├───────────────────────────────────────────────┤
│ [ Ganti Foto ] [ Scan Ulang ]    │ Total Berat : 16,14 Ton (16.140 Kg)           │
│                                  │ GRAND TOTAL : Rp 312.870.000,-                │
│                                  │ ℹ Jadwal Bayar Otomatis (H+30):               │
│                                  │   Jumat, 9 Januari 2027 (Tersedia ✓)          │
│                                  │                                               │
│                                  │ [ Batal ]  [ ✓ Buat PO (.xlsx) & Jadwalkan ]  │
└──────────────────────────────────┴───────────────────────────────────────────────┘
```

### 7.3 Prinsip UX Kunci
1. **Zero-Friction Paste dari WhatsApp Web**: Listener `window.addEventListener("paste", ...)` saat tab `Buat PO (Foto)` aktif langsung menangkap screenshot/gambar yang disalin dari WhatsApp Web.
2. **Tabular Numbers & Live Recalculation**: Semua kolom Qty, Kg, Harga, dan Subtotal menggunakan `font-family: var(--font-mono); font-variant-numeric: tabular-nums;` dan langsung menghitung ulang tanpa refresh saat satu angka pun diubah.
3. **Visual Confidence & Stock Alerts**:
   - Titik warna di samping produk: Hijau (`cocok pasti`), Kuning (`cek ulang`), Merah (`belum cocok katalog — wajib pilih`).
   - Badge khusus Kertopaten: `READY JKT` (hijau), `READY SBY` (biru), `KONFIRMASI` (kuning peringatan agar admin ingat konfirmasi stok ke PT. Kertopaten).
4. **Akses Mobile di Jaringan Kantor (LAN)**: Jika server dijalankan dengan `--host 0.0.0.0`, staf dapat membuka `http://<IP-PC-Kantor>:8000` dari HP untuk memfoto langsung catatan direktur; layout responsif otomatis menyusun foto di atas dan form di bawah.
   - *Catatan browser mobile*: `<input type="file" accept="image/*" capture="environment">` tetap bekerja pada HTTP lokal (LAN) tanpa harus setup HTTPS (berbeda dengan `getUserMedia()` yang mewajibkan HTTPS). Ini jauh lebih sederhana dan reliabel!

---

## 8. Arsitektur Teknis, Skema Data & Kontrak API

### 8.1 Struktur Modul Baru (Minimal & Modular)

Menjaga filosofi codebase `po_reminder` yang bersih dan hemat dependensi:

```
po_reminder/
├── catalog.py        # BARU: Seeder tableconvert.csv, alias dictionary, fuzzy matcher produk
├── photo_ocr.py      # BARU: Image preprocessing + 4 pluggable free OCR adapters + line parser
├── po_generator.py   # BARU: Builder .xlsx (Meroke) & .docx (Kertopaten) + penomoran tahunan
├── templates/        # BARU: Base template bersih (kertopaten_base.docx, meroke_base.xlsx)
├── ledger.py         # UPDATE: Tambah 4 tabel baru + metode CRUD produk, dokumen PO, sequence
├── web_api.py        # UPDATE: Tambah endpoint /api/po-photo/*, /api/po-documents/*, /api/catalog/*
└── web/              # UPDATE: View Buat PO (Foto), Split-Pane Editor, Tab Katalog Harga
```

**Dependensi Tambahan (Minimal & Opsional):**
- **Wajib**: `Pillow>=10.0` (untuk auto-EXIF rotation, resize, dan preprocessing citra bleed-through). `openpyxl` dan `python-docx` sudah terpasang!
- **Opsional (untuk 100% offline non-LLM)**: `rapidocr-onnxruntime` (ringan ~30 MB, CPU-only, tanpa PyTorch/CUDA).
- **Zero SDK tambahan** untuk `ollama_local`, `gemini_free`, dan `ocrspace_free` — semuanya cukup memakai `urllib.request` bawaan Python!

### 8.2 Evolusi Skema Database SQLite (`ledger.py`)

```mermaid
erDiagram
    PRODUCTS ||--o{ PO_LINE_ITEMS : references
    PO_DOCUMENTS ||--o{ PO_LINE_ITEMS : contains
    PO_DOCUMENTS ||--|| PAYMENTS : schedules
    PAYMENTS ||--o{ ATTACHMENTS : stores

    PRODUCTS {
        int id PK
        string vendor "meroke|kertopaten"
        string catalog_name "Nama resmi di pricelist CSV"
        string po_display_name "Nama cetak di file PO"
        string packaging "mis. @50 Kg/Zak | @24x1 Kg/Dus"
        string unit_mode "ton|dus"
        real kg_per_dus "24 | 12 | 20 | 0"
        string price_per_kg "Decimal string"
        string warehouse "ALL|JAKARTA|SURABAYA"
        string stock_info "READY JKT|READY SBY|KONFIRMASI|-"
        string aliases_json "JSON list kata kunci & singkatan"
        string price_date "Tanggal berlaku pricelist"
        int active "1|0"
        string updated_at
    }

    PO_DOCUMENTS {
        int id PK
        string po_id FK
        string vendor
        int seq_number "Nomor urut Kertopaten (nullable utk Meroke)"
        string po_date "YYYY-MM-DD"
        string pickup_date "YYYY-MM-DD"
        string driver_name
        string vehicle_no
        string warehouse
        string transport_mode
        string total_weight_kg "Decimal string"
        string grand_total "Decimal string"
        string generated_file_name
        string generated_file_path
        string source_photo_path
        string ocr_engine
        string ocr_raw_text
        string created_at
    }

    PO_LINE_ITEMS {
        int id PK
        int po_doc_id FK
        int line_no
        int product_id FK
        string display_name
        string packaging_label
        string qty_input "Decimal string"
        string unit_input "ton|kg|dus"
        real kg_per_dus
        string total_kg "Decimal string"
        string unit_price "Decimal string"
        string subtotal "Decimal string"
        real match_confidence
        string raw_ocr_line
    }

    PO_SEQUENCES {
        string vendor PK
        int year PK
        int last_seq
        string updated_at
    }
```

### 8.3 Konfigurasi Baru di `config.toml`

```toml
[po_generator]
# Lokasi penyimpanan file PO hasil generate (otomatis dibuat subfolder per vendor/tahun)
output_dir = "generated_po"
# Opsional: override folder output spesifik per vendor (mis. langsung ke D:/PO/2026/Meroke)
# meroke_output_dir = "D:/PO/2026/Meroke"
# kertopaten_output_dir = "D:/PO/2026/Kertopaten"

# Engine OCR gratis: "rapidocr_local" | "ollama_local" | "gemini_free" | "ocrspace_free"
ocr_engine = "gemini_free"
ollama_url = "http://127.0.0.1:11434"
ollama_model = "qwen2.5vl:3b"
gemini_model = "gemini-2.5-flash"
gemini_key_env = "PO_GEMINI_API_KEY"
ocrspace_key_env = "PO_OCRSPACE_API_KEY"

# Default logistik & identitas dokumen
company_name_meroke = "PO. TOKO TANI MAKMUR - BANDUNG"
company_delivery_kertopaten = "Kios Tani Makmur – Jl. Kopo No. 316 Bandung"
director_name = "Buddy Setiawan"
director_title = "DIREKTUR"
default_driver = "Surya"
default_vehicle = "D-8401-ED"
default_warehouse = "CIBITUNG"
default_transport = "SENDIRI"
fleet_presets = [
  { driver = "Surya", vehicle = "D-8401-ED" }
]
```

### 8.4 Kontrak REST API (`web_api.py`)

| Method | Endpoint | Fungsi |
|---|---|---|
| `POST` | `/api/po-photo/parse` | Terima foto (`image_b64`, `file_name`, `vendor_hint?`), jalankan preprocessing + Free OCR + fuzzy matching katalog, kembalikan draft terstruktur (`vendor`, `items`, `warnings`, `suggested_po_id`, `next_seq`, `estimated_pay_date`). |
| `POST` | `/api/po-photo/preview-schedule` | Hitung estimasi `pay_date` + alasan penyesuaian (libur/weekend/bentrok) secara live saat user mengubah vendor atau `pickup_date` di form verifikasi. |
| `POST` | `/api/po-documents/generate` | Validasi final payload, generate `.xlsx`/`.docx`, simpan ke folder lokal, increment sequence (Kertopaten), simpan `po_documents` + `po_line_items` + `attachments`, jadwalkan otomatis ke `payments`, kembalikan `doc_id`, `download_url`, `saved_path`, dan `payment`. |
| `GET` | `/api/po-documents` | Daftar riwayat PO yang dibuat lewat fitur foto (beserta ringkasan & link unduh). |
| `GET` | `/api/po-documents/{id}/download` | Unduh file `.xlsx` / `.docx` hasil generate. |
| `GET` | `/api/catalog` | Ambil daftar produk katalog (filter `vendor`, `q`, `active`). |
| `POST` | `/api/catalog` | Tambah atau perbarui item produk katalog (harga, alias, `kg_per_dus`, info stok). |
| `POST` | `/api/catalog/import-csv` | Import / sinkronisasi massal dari file CSV pricelist format `tableconvert.csv`. |

---

## 9. Penanganan Risiko, Edge Cases & Keamanan

| Area | Risiko / Edge Case | Mitigasi |
|---|---|---|
| **Akurasi OCR Tulisan Tangan** | Angka `3.000` terbaca `3000` atau `30.000`, atau `5 dus` terbaca `50 dus`. | Wajib melewati **Split-Pane Verification Workbench** (tidak pernah auto-generate tanpa persetujuan manusia); foto di-zoom berdampingan dengan angka hasil OCR; baris dengan confidence < 85% disorot kuning/merah. |
| **Ketiadaan Internet / API Key** | User memakai `gemini_free` lalu internet mati atau kuota harian habis. | Otomatis tampilkan opsi 1-klik **"Coba Engine Offline (`rapidocr_local`)"** atau lanjutkan input cepat manual dengan foto tetap terbuka di panel kiri — operasional tidak pernah terblokir. |
| **Perubahan Harga Mendadak** | Harga di catatan/telepon berbeda dari pricelist CSV bulan lalu. | Kolom **Harga/Kg** di layar verifikasi selalu editable per transaksi, ditambah opsi centang *"Simpan harga baru ini ke Katalog"* agar pricelist selalu mutakhir. |
| **Tabrakan Nomor PO Kertopaten** | Admin membuat PO di luar aplikasi (mis. manual `sm-50`), lalu aplikasi menyarankan `50`. | Saat menyarankan `next_seq`, sistem mengambil `max(po_sequences.last_seq, max_seq_di_tabel_payments_tahun_ini) + 1`, dan memvalidasi keunikan `po_id` sebelum generate. |
| **File Terkunci di Windows** | File `.xlsx`/`.docx` tujuan sedang dibuka di Microsoft Excel/Word. | Jika `PermissionError` saat menulis nama file yang sama, otomatis tambahkan suffix timestamp atau `(2)` dan beri tahu user path aktualnya. |
| **Keamanan & Privasi** | Foto di-upload dalam base64; path traversal pada download/output. | Batasi ukuran payload foto (maks 15 MB), sanitasi nama file via `_safe_filename()`, validasi `is_relative_to()` pada seluruh endpoint download, dan simpan API key gratis hanya di `.env` (tidak pernah di `config.toml` atau frontend). |

---

## 10. Strategi Pengujian (Verification Plan)

1. **Unit Tests Katalog & Matcher (`tests/test_catalog.py`)**:
   - Parsing & deduplikasi [tableconvert.csv](file:///c:/Users/USER/Downloads/tableconvert.csv) (validasi jumlah produk bersih Meroke & Kertopaten).
   - Matching seluruh baris dari sampel [Po Meroke.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Meroke.jpeg) (6 item) dan [Po Kertopaten.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Kertopaten.jpeg) (4 item) termasuk context carry-over (`Tawon 16` → `Tawon @ 5kg`), typo `Kalinitra`/`Kalintra`, `Provit maxi`/`Provit Vitai`, dan gudang `KSP-50`.
2. **Unit & Golden-File Tests Generator (`tests/test_po_generator.py`)**:
   - Generate `.xlsx` Meroke → verifikasi struktur sel, formula (`=A{r}*1000*L{r}`, `=E{r}*L{r}`, `=SUM(...)`), border, dan footer logistik.
   - Generate `.docx` Kertopaten → verifikasi **round-trip** menggunakan `extract_po()` eksisting! Artinya file `.docx` hasil generate harus lolos 100% dibaca oleh `po_reminder/extract.py` dengan `po_id`, `vendor`, `total`, dan `pickup_date` yang identik.
   - Uji reset tahunan `po_sequences` (`2026` seq 49 → `2027` seq 1).
3. **Integration Tests End-to-End (`tests/test_photo_po_api.py`)**:
   - Mock output OCR → `POST /api/po-photo/parse` → `POST /api/po-documents/generate` → verifikasi file fisik terbuat, record masuk ke `payments`, `po_documents`, `po_line_items`, `attachments` (2 lampiran: foto + dokumen PO), dan `audit_logs`.
4. **Uji Manual Visual**:
   - Buka hasil `.xlsx` di Microsoft Excel (pastikan semua formula menghitung tanpa `#VALUE!` dan muat 1 halaman Landscape saat Print Preview).
   - Buka hasil `.docx` di Microsoft Word (pastikan alignment tab stop, margin kop surat, dan tanda tangan identik dengan `sm-49 PO KERTOPATEN.docx`).
   - Uji foto langsung dari kamera HP ke server lokal LAN.

---

## 11. Rencana Implementasi Bertahap

| Fase | Ruang Lingkup | Estimasi Output Utama |
|---|---|---|
| **Fase 1: Data, Katalog & Generator (Backend Core)** | Skema DB baru di `ledger.py`, seeder + fuzzy matcher di `catalog.py`, generator `.xlsx` & `.docx` di `po_generator.py`, auto-sequence tahunan, unit tests. | Dapat men-generate file PO Meroke & Kertopaten yang persis standar + lolos round-trip `extract.py`. |
| **Fase 2: Free OCR Pipeline** | `photo_ocr.py` dengan preprocessing citra (bleed-through removal, auto-EXIF) + 4 adapter gratis (`rapidocr_local`, `ollama_local`, `gemini_free`, `ocrspace_free`) + parser baris. | Foto [Po Meroke.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Meroke.jpeg) & [Po Kertopaten.jpeg](file:///d:/Railan/apl/automation-purchase/bahan/Po%20Kertopaten.jpeg) ter-parse menjadi draft item terstruktur. |
| **Fase 3: API & Web Workbench UI** | Endpoint REST di `web_api.py`, view `Buat PO (Foto)` (kamera/upload/Ctrl+V paste + Split-Pane Zoom/Rotate + live calculator), tab `Katalog Harga`, dan preview lampiran foto di Detail Drawer PO. | Alur lengkap end-to-end dapat digunakan langsung di browser Desktop & HP. |
| **Fase 4: QA, Polish & Dokumentasi** | Uji menyeluruh pada 2 foto sampel, uji print layout Excel/Word, update `README.md` / `TUTORIAL.md` untuk panduan setup Free OCR (Gemini Free Key / Ollama / Offline). | Siap dipakai harian oleh tim operasional. |

---

## 12. Keputusan Konfirmasi Final (Approved)

1. **Berat per Dus**: Kertopaten dusan = **20 Kg/dus** (default untuk semua item dus Kertopaten); Meroke dusan = **24 Kg/dus** (`@24x1 Kg/Dus`) dan **12 Kg/dus** (`@24x500 Gr/Dus`), dapat diedit per produk di Master Katalog.
2. **Katalog `Provit Maxi`**: Baris `Provit Vitai` (Rp 42.000) di CSV dibersihkan menjadi **`Provit Maxi`** (dengan `Provit Vitai` sebagai alias). Untuk `MerokeMOP/KCL (Halus) EX Uzbekistan`, kedua harga (`9.000` & `9.400`) disimpan sebagai 2 varian agar admin dapat memilih/menonaktifkan lewat Katalog UI.
3. **Total Berat Excel Meroke**: Angka total berat tetap dalam satuan Kg dengan label kolom `F` diperbaiki menjadi **`Kg`** (bukan `Ton`).
