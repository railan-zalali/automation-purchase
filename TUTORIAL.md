# Tutorial Penggunaan Sistem Pengingat Pembayaran PO

Panduan langkah demi langkah untuk memasang, menjalankan, dan menjadwalkan sistem pengingat
pembayaran PO (Kertopaten & Meroke).

---

## 1. Prasyarat

| Kebutuhan | Wajib? | Keterangan |
|---|---|---|
| Python 3.11+ | Ya | Cek dengan `python --version` |
| LibreOffice | Untuk `.doc` / konversi | Sistem mendeteksi otomatis di lokasi instalasi umum |
| `pdftotext` (Poppler) | Opsional | Hanya untuk membaca PDF bertext layer |
| Tesseract + `pdftoppm` | Opsional | Hanya untuk OCR PDF hasil scan |

> File **`.xlsx`** dan **`.docx`** tidak memerlukan LibreOffice. File **`.doc`** memerlukannya.

---

## 2. Instalasi

Buka terminal di folder proyek (`po_reminder_system`), lalu pilih salah satu cara berikut.

### Cara A — virtualenv (disarankan)

**Windows (PowerShell/CMD):**
```bat
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

**Linux/macOS:**
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Jalankan aplikasi dengan `.venv\Scripts\python -m po_reminder ...` (Windows) atau
`.venv/bin/python -m po_reminder ...` (Linux/macOS).

### Cara B — Python global

```bash
python -m pip install -r requirements.txt
```

> Di Windows, paket `tzdata` wajib ada. Paket ini sudah tercantum di `requirements.txt`.
> Tanpa `tzdata`, aplikasi akan memberi peringatan dan memakai zona waktu lokal.

---

## 3. Struktur folder

```
po_reminder_system/
├─ config.toml              # konfigurasi utama
├─ .env                     # rahasia SMTP/webhook (jangan dibagikan)
├─ .env.example             # template .env
├─ run_daily.bat            # otomatisasi harian Windows
├─ run_daily.sh             # otomatisasi harian Linux/macOS
├─ inbox/                   # taruh PO baru di sini
├─ arsip/                   # file yang sudah diproses (jangan di-ingest ulang)
├─ sample_inputs/           # contoh file PO
├─ po_reminder/             # kode aplikasi
├─ data/po_reminder.db      # database status & jadwal
├─ logs/                    # log aplikasi
└─ reports/                 # laporan CSV/XLSX
```

Selalu jalankan perintah dari **folder root proyek**, karena `config.toml` dan folder
`inbox/`, `data/`, `logs/`, `reports/` dihitung dari lokasi tersebut.

---

## 4. Konfigurasi (`config.toml`)

### Vendor dan tenggat

```toml
[vendors.kertopaten]
payment_days = 45          # tenggat = tanggal ambil + 45 hari
keywords = ["kertopaten"]  # untuk mengenali vendor dari nama file/isi dokumen

[vendors.meroke]
payment_days = 30
keywords = ["meroke"]
```

### Hari libur

```toml
[schedule]
holidays = ["2026-12-25", "2027-01-01"]
```

Isi dengan tanggal libur nasional/cuti bersama. Tanggal libur diperlakukan seperti akhir pekan.

### Jadwal pengingat

```toml
[reminders]
lead_days = [7, 3, 1, 0]
```

Artinya pengingat dikirim 7, 3, 1, dan 0 hari sebelum tanggal bayar. Jika jatuh di akhir
pekan/libur, pengingat dimajukan ke hari kerja sebelumnya.

### Folder sumber file PO

Tidak semua PO berada di satu folder; biasanya tiap vendor punya folder sendiri. Semua folder
didaftarkan di `[inbox]`:

```toml
[inbox]
dirs = ["inbox", "D:/PO/2026/Meroke", "D:/PO/2026"]
max_age_days = 60
ignore = ["pelunasan", "template", "pricelist", "hitung tawon"]
```

| Opsi | Arti |
|---|---|
| `dirs` | Folder yang dipindai tiap hari, boleh banyak, dipindai rekursif |
| `max_age_days` | Hanya file yang diubah dalam N hari terakhir yang diproses (`0` = semua) |
| `ignore` | Nama file yang mengandung kata ini dilewati, huruf besar-kecil tidak berpengaruh |

Catatan penting:
- File yang sama **tidak** diproses dua kali walau folder induk dan subfolder sama-sama didaftarkan
  (mis. `D:/PO/2026` sudah memuat folder `Meroke`).
- File **pelunasan** (bukti pembayaran) masuk daftar `ignore`, jadi tidak pernah dianggap sebagai PO.
- `max_age_days` hanya sobbing saat pertama kali memproses file. PO yang **sudah** masuk ledger
  tetap dipantau walau file-nya sudah lama. Backfill penuh: `ingest --all`.
- `ingest` tanpa argumen memakai `dirs`. `--archive` hanya memindahkan file yang ada **di dalam folder
  proyek**; file di `D:\PO` dibiarkan di tempat aslinya.

---

## 5. Mengisi `.env` (khusus email/webhook)

Salin template lalu isi:

```bash
copy .env.example .env        # Windows
cp .env.example .env          # Linux/macOS
```

Isi `.env`:

```dotenv
PO_SMTP_USER=alamatpengirim@gmail.com
PO_SMTP_PASSWORD=app-password-gmail
PO_WEBHOOK_URL=
```

> Gunakan **App Password** Gmail, bukan password akun biasa.
> File `.env` sudah masuk `.gitignore`; jangan pernah di-commit atau dibagikan.

Aktifkan kanal di `config.toml`:

```toml
[notifiers.email]
enabled = true
smtp_host = "smtp.gmail.com"
smtp_port = 465
user_env = "PO_SMTP_USER"           # NAMA variabel, bukan alamat/password
password_env = "PO_SMTP_PASSWORD"   # NAMA variabel, bukan password
from = "alamatpengirim@gmail.com"   # sebaiknya sama dengan PO_SMTP_USER
to = ["tujuan@example.com"]
```

> Jangan menaruh password di `config.toml`. CLI memuat `.env` otomatis, jadi
> `python -m po_reminder remind --send` juga bisa dipakai di luar skrip harian.
> Uji koneksi dengan `python -m po_reminder test-notifier`.

Untuk webhook (Telegram/Slack/gateway WA):

```toml
[notifiers.webhook]
enabled = true
url_env = "PO_WEBHOOK_URL"
text_field = "text"
extra = { chat_id = "123456789" }
```

> Jika `[notifiers.console] enabled = true` dan kanal lain masih nonaktif, pengingat hanya
> dicetak ke log tetapi tetap ditandai terkirim. Aktifkan email/webhook agar benar-benar terkirim.

---

## 6. Alur pemakaian harian

1. Simpan file PO baru ke folder PO masing-masing vendor (lihat `[inbox] dirs` di `config.toml`).
2. Jalankan ingest untuk membaca dan menjadwalkan:
   ```bash
   python -m po_reminder ingest          # semua folder dari [inbox] dirs
   ```
3. Lihat jadwal:
   ```bash
   python -m po_reminder list
   ```
4. Kirim pengingat yang jatuh tempo:
   ```bash
   python -m po_reminder remind           # dry-run, hanya menampilkan
   python -m po_reminder remind --send    # kirim sungguhan
   ```
5. Setelah pembayaran dilakukan:
   ```bash
   python -m po_reminder mark-paid "46/TM/X/2026"
   ```

`ingest` aman dijalankan berulang:
- PO yang sama dan tidak berubah → `tidak berubah`
- PO berubah tanggal/total → dijadwalkan ulang
- PO yang sudah lunas tidak bisa diubah diam-diam

---

## 7. Perintah CLI lengkap

| Perintah | Fungsi |
|---|---|
| `python -m po_reminder ingest` | Baca PO dari folder di `[inbox] dirs`, validasi, jadwalkan, simpan, buat laporan |
| `python -m po_reminder ingest PATH...` | Sama, tapi dengan file/folder tertentu |
| `python -m po_reminder ingest --archive arsip` | Archive file yang diproses (hanya file di folder proyek) |
| `python -m po_reminder ingest --all` | Abaikan batas `max_age_days`, proses semua file |
| `python -m po_reminder list` | Tampilkan seluruh jadwal |
| `python -m po_reminder list --status scheduled` | Tampilkan hanya yang belum lunas (`paid`/`all` juga tersedia) |
| `python -m po_reminder report` | Buat ulang laporan CSV + XLSX |
| `python -m po_reminder remind` | Dry-run pengingat hari ini |
| `python -m po_reminder remind --send` | Kirim pengingat sungguhan |
| `python -m po_reminder remind --today 2026-12-04` | Simulasi tanggal tertentu |
| `python -m po_reminder mark-paid PO_ID` | Tandai PO lunas (mengisi tanggal lunas) |
| `python -m po_reminder mark-unpaid PO_ID` | Batalkan lunas & reset riwayat pengingat |
| `python -m po_reminder cancel PO_ID` | Hapus PO dari jadwal |
| `python -m po_reminder reset-schedule --yes` | Hapus semua jadwal belum lunas (setelah config berubah) |
| `python -m po_reminder test-notifier` | Kirim pesan uji ke semua kanal aktif |
| `python -m po_reminder convert DIR --to docx` | Konversi batch `.doc` → `.docx` |
| `python -m po_reminder convert DIR --to pdf` | Konversi batch → PDF |
| `python -m pytest -q` | Jalankan seluruh tes |

Opsi global:
```bash
python -m po_reminder --config config.toml --verbose list
```

---

## 8. Aturan tanggal pembayaran

| Aturan | Contoh |
|---|---|
| Tenggat awal | Tanggal ambil + 45 hari (Kertopaten) / + 30 hari (Meroke) |
| Sabtu | Digeser maju ke Senin (+2 hari) |
| Minggu | Digeser maju ke Senin (+1 hari) |
| Hari libur | Digeser ke hari kerja berikutnya |
| Bentrok | `max_per_day` pembayaran/hari (default 1); PO dengan tenggat lebih awal diprioritaskan |

Pembayaran **tidak pernah lebih awal** dari tenggat asli. Bila satu pembayaran per hari membuat PO melewati
termin, naikkan `schedule.max_per_day` di `config.toml` (mis. `2`).

**Pengingat 3 hari:** `lead_days = [7, 3, 1, 0]`. Jika T-3 dan T-1 jatuh pada hari yang sama (pembayaran
Senin), sistem mengirim T-3 dan menandai T-1 `superseded`, sehingga pengingat 3 hari tetap terkirim tanpa
dua email di hari yang sama.

---

## 9. Format file yang didukung

| Format | Rekomendasi | Catatan |
|---|---|---|
| `.xlsx` | **Paling disarankan** | Angka numerik asli, struktur sel utuh |
| `.docx` | Baik | Menggunakan `python-docx` |
| `.doc` | Baik | Perlu LibreOffice untuk konversi otomatis |
| `.pdf` (teks) | Cadangan | Posisi teks bisa berubah; wajib diverifikasi |
| `.pdf` (scan) | Cadangan terakhir | Perlu OCR; akurasi lebih rendah |

**Saran:** gunakan file asli `.xlsx`/`.doc`, bukan hasil ekspor PDF.

Data yang wajib ada di dokumen:
- Nomor PO (format `Nomor PO. : ...`) — jika tidak ada, dibuat otomatis
- Tanggal pengambilan setelah kata `diambil`
- Baris total `JUMLAH ... = Rp ...` atau `Total ... = Rp ...`
- Nama vendor yang cocok dengan `keywords` di `config.toml`

---

## 10. Otomatisasi harian

### Windows — Task Scheduler

Uji dulu:
```bat
run_daily.bat
```

Buat tugas harian jam 08:00 (ganti path sesuai lokasi proyek):
```bat
schtasks /Create /TN "PO_Reminder_Harian" /TR "C:\path\ke\po_reminder_system\run_daily.bat" /SC DAILY /ST 08:00 /F
schtasks /Query /TN "PO_Reminder_Harian" /V /FO LIST
schtasks /Run   /TN "PO_Reminder_Harian"
```

Aktifkan **Start when available** agar tugas yang terlewat (PC mati/sleep) dijalankan saat PC hidup lagi:
```powershell
$t = Get-ScheduledTask -TaskName "PO_Reminder_Harian"
$t.Settings.StartWhenAvailable = $true
Set-ScheduledTask -TaskName "PO_Reminder_Harian" -Settings $t.Settings
```

Atau lewat GUI Task Scheduler:
1. **Create Basic Task** → nama bebas
2. Trigger: **Daily**, jam `08:00`
3. Action: **Start a program** → pilih `run_daily.bat`
4. **Start in**: folder proyek (opsional, skrip sudah `cd` sendiri)
5. Centang **Run task as soon as possible after a scheduled start is missed**

> Tugas yang dibuat tanpa hak admin berjalan **hanya saat user login** (*Interactive only*).
> Agar tetap jalan saat logout, buat tugas sebagai `SYSTEM` dari PowerShell/CMD **as Administrator**:
> `schtasks /Create /TN "PO_Reminder_Harian" /TR "...\run_daily.bat" /SC DAILY /ST 08:00 /RU SYSTEM /F`

### Linux/macOS — cron

```bash
chmod +x run_daily.sh
crontab -e
```

Tambahkan (Senin–Jumat jam 08:00):
```cron
0 8 * * 1-5 /path/ke/po_reminder_system/run_daily.sh
```

Skrip harian akan:
1. Memuat `.env`
2. `ingest inbox/ --archive arsip` (file yang berhasil diproses pindah ke `arsip/`)
3. `remind --send`
4. Menulis ringkasan ke `logs/run_daily.log`

> `arsip/` adalah arsip, bukan input. Jika PO perlu di-ingest ulang, pindahkan filenya kembali ke `inbox/`.

Kedua skrip otomatis memakai `.venv` jika tersedia.

---

## 11. Laporan dan log

| Lokasi | Isi |
|---|---|
| `reports/jadwal_pembayaran_<tanggal>.csv` | Jadwal lengkap, bisa dibuka Excel |
| `reports/jadwal_pembayaran_<tanggal>.xlsx` | Versi Excel dengan total otomatis |
| `logs/po_reminder.log` | Log aplikasi (rotasi 2 MB, 5 backup) |
| `logs/run_daily.log` | Ringkasan tiap eksekusi harian |
| `data/po_reminder.db` | Database SQLite status PO & riwayat pengingat |

---

## 12. Troubleshooting

### `ModuleNotFoundError: No module named 'tzdata'`
Jalankan:
```bash
python -m pip install tzdata
```
Atau pastikan memakai Python dari `.venv` yang sudah di-install `requirements.txt`.

### `Environment variable 'PO_SMTP_...' belum diisi`
- Pastikan `.env` ada dan berisi `PO_SMTP_USER` serta `PO_SMTP_PASSWORD`.
- Pastikan `config.toml` berisi **nama** variabel (`user_env`/`password_env`), bukan password.
- Uji dengan `python -m po_reminder test-notifier`.

### Pengingat T-3 tidak terlihat
Untuk pembayaran hari Senin, T-3 dan T-1 sama-sama jatuh pada hari Jumat. Sistem mengirim T-3 dan menandai
T-1 `superseded`; ini normal dan bukan bug.

### Laporan gagal ditulis (`PermissionError: ... .xlsx`)
File `reports/jadwal_pembayaran_<tanggal>.xlsx` sedang dibuka di Excel. Tutup file tersebut lalu jalankan
`python -m po_reminder report`. Jalur jadwal & pengingat tetap aman — hanya penulisan laporan yang dilewati.

### PO di folder lain tidak terbaca
- Cek `[inbox] dirs` di `config.toml`; folder dipindai rekursif.
- Kalau file-nya bernama "PELUNASAN" (bukti bayar) atau "Template"/"Pricelist", masukkan ke `[inbox] ignore`.
- Kalau file PO-nya berumur lebih dari `[inbox] max_age_days`, naikkan nilainya atau pakai `ingest --all`.

### `LibreOffice (soffice) tidak ditemukan`
- Install LibreOffice, lalu cek:
  ```bat
  "C:\Program Files\LibreOffice\program\soffice.exe" --version
  ```
- Sistem mencari otomatis di `C:\Program Files\LibreOffice\...`; jika tetap gagal,
  tambahkan folder `program` LibreOffice ke `PATH`.

### `Konversi ... gagal`
- Pastikan file tidak sedang dibuka di Word/LibreOffice.
- Coba jalankan `python -m po_reminder convert inbox/ --to docx` untuk melihat detail.

### `Vendor tidak dikenali`
Nama file atau isi dokumen tidak mengandung `keywords` vendor. Tambahkan kata kunci di
`config.toml`, misalnya:
```toml
keywords = ["kertopaten", "kertopaten kencana"]
```

### `total ... tidak sama dengan jumlah item`
Nilai total di dokumen tidak cocok dengan rincian item. Periksa kembali file sumber;
PO yang gagal tidak dijadwalkan dan dilaporkan di output.

### `tanggal pengambilan ('diambil ...') tidak ditemukan`
Pastikan dokumen memuat kata `diambil` diikuti tanggal, misalnya:
`Rencana diambil Hari Senin, Tgl 02 November 2026`.

### Ada peringatan `nama hari tidak cocok`
Nama hari (mis. "Rabu") berbeda dengan tanggal sebenarnya. Perbaiki dokumen, lalu ingest ulang.
PO tetap dijadwalkan berdasarkan tanggalnya.

### `PO ... sudah LUNAS tetapi data berubah`
PO sudah ditandai lunas, tetapi file baru berisi total/tanggal berbeda. Periksa manual.
Jika memang perlu dijadwalkan ulang, hapus dulu statusnya dari database (backup dulu).

### PDF terbaca aneh / total salah
Gunakan file asli `.xlsx` atau `.doc`. Jalur PDF bergantung pada tata letak dan versi
`pdftotext`, sehingga rawan salah baca.

### File `.doc` lama tidak terbaca
Konversi dulu ke `.docx`:
```bash
python -m po_reminder convert inbox/ --to docx --out converted
```
Lalu lakukan `ingest` pada folder `converted/`.

---

## 13. Backup dan reset data

Backup:
```bash
copy data\po_reminder.db data\po_reminder.backup.db     # Windows
cp data/po_reminder.db data/po_reminder.backup.db       # Linux/macOS
```

Reset jadwal (hati-hati, semua status hilang):
```bash
del data\po_reminder.db        # Windows
rm data/po_reminder.db         # Linux/macOS
python -m po_reminder ingest inbox/
```

Reset jadwal yang belum lunas saja (PO `paid` dipertahankan), misalnya setelah mengubah
`payment_days`/`holidays`:
```bash
python -m po_reminder reset-schedule --yes
python -m po_reminder ingest inbox/
```

---

## 14. Alur singkat (cheat sheet)

```bash
# 1. Install
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# 2. Masukkan PO ke inbox/, lalu:
python -m po_reminder ingest inbox/

# 3. Cek jadwal
python -m po_reminder list

# 4. Uji pengingat (tidak mengirim)
python -m po_reminder remind
python -m po_reminder remind --today 2026-12-04

# 5. Uji kanal, lalu kirim sungguhan
python -m po_reminder test-notifier
python -m po_reminder remind --send

# 6. Setelah dibayar
python -m po_reminder mark-paid "46/TM/X/2026"

# 7. Otomatis tiap hari
run_daily.bat          # Windows
./run_daily.sh         # Linux/macOS
```
