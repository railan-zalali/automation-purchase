# Sistem Pengingat Pembayaran PO (Kertopaten & Meroke)

> **Panduan lengkap:** lihat [TUTORIAL.md](TUTORIAL.md) untuk instalasi, konfigurasi,
> pemakaian harian, penjadwalan otomatis, dan troubleshooting.

## Cara pakai
```bash
pip install -r requirements.txt          # + LibreOffice (soffice) untuk .doc
python -m po_reminder ingest             # pakai folder dari [inbox] dirs di config.toml
python -m po_reminder ingest folder_po/  # baca, validasi, jadwalkan, simpan, buat laporan CSV+XLSX
python -m po_reminder ingest --archive arsip  # arsipkan file yang sudah diproses
python -m po_reminder ingest --all       # abaikan batas umur file (backfill arsip lama)
python -m po_reminder remind             # dry-run; tambahkan --send untuk kirim sungguhan
python -m po_reminder list --status scheduled
python -m po_reminder report
python -m po_reminder mark-paid "46/TM/X/2026"
python -m po_reminder test-notifier      # kirim pesan uji ke semua kanal aktif
python -m po_reminder mark-unpaid "46/TM/X/2026"
python -m po_reminder cancel "46/TM/X/2026"
python -m po_reminder reset-schedule --yes  # hapus jadwal belum lunas (setelah config berubah)
python -m po_reminder convert folder_po/ --to docx   # konversi batch (opsional)
python -m pytest                          # 75 tes
```
Jadwalkan `remind --send` sekali sehari (cron, mis. `0 8 * * 1-5`). Aman dijalankan berulang
(idempoten) dan tahan telat: bila job mati beberapa hari, hanya pengingat paling mendesak yang dikirim.

## Sumber file (folder PO)
Folder masukan diatur di `config.toml` pada bagian `[inbox]`:
```toml
[inbox]
dirs = ["inbox", "D:/PO/2026/Meroke", "D:/PO/2026"]
max_age_days = 60
ignore = ["pelunasan", "template", "pricelist", "hitung tawon"]
```
- `dirs` boleh banyak dan dipindai **rekursif**. File yang sama tidak diproses dua kali walau
  induk dan subfolder sama-sama didaftarkan (mis. `D:/PO/2026` sudah memuat `Meroke`).
- `max_age_days` = hanya file yang diubah dalam N hari terakhir yang diproses, supaya arsip lama tidak
  dibanjiri pengingat TERLAMBAT. **PO yang sudah masuk ledger tetap dipantau** meski file-nya sudah tua.
  Gunakan `ingest --all` untuk memproses semuanya sekaligus.
- `ignore` = nama file yang mengandung kata tersebut dilewati (tidak huruf besar-kecil). Ini untuk
  file **pelunasan** (bukti pembayaran) dan file non-PO.
- `ingest` tanpa argumen memakai `dirs`; `--archive` hanya memindahkan file yang berada **di dalam folder
  proyek** — file di `D:\PO` tetap di tempat aslinya.

## Aturan tanggal (`po_reminder/scheduler.py`)
| Aturan | Implementasi |
|---|---|
| Tenggat | tgl ambil + 45 hari (Kertopaten) / + 30 hari (Meroke), diatur di `config.toml` |
| Sabtu/Minggu | digeser **maju** ke Senin (Sabtu +2, Minggu +1) |
| Libur nasional | opsional di `config.toml` (`schedule.holidays`), dilewati seperti akhir pekan |
| Bentrok | `max_per_day` pembayaran/hari (default 1). PO dengan tenggat awal lebih dulu mendapat tanggal; yang lain ke hari kerja berikutnya yang kosong. Ledger SQLite membuat PO baru tidak menabrak jadwal lama |

`max_per_day = 2` (atau lebih) dapat dipakai bila aturan satu pembayaran per hari membuat PO melewati
termin kontraktual. Konsekuensinya kas keluar bisa menumpuk di hari yang sama.

**Asumsi yang perlu dikonfirmasi:** "Senin minggu yang sama" diartikan *Senin berikutnya* (pembayaran tidak
pernah lebih awal dari tenggat). Bila maksudnya Senin sebelumnya (minggu ISO), ubah `adjust_deadline`.

**Pengingat 3 hari:** `lead_days = [7, 3, 1, 0]`. Bila beberapa lead jatuh pada hari yang sama (pembayaran
Senin: T-3 dan T-1 sama-sama Jumat), sistem mengirim lead paling awal (T-3) dan menandai T-1 `superseded`.
Jadi pengingat 3 hari tetap terkirim, tanpa dua email di hari yang sama.

## Evaluasi format input
| | Excel (.xlsx) | Word (.docx) | Word lama (.doc) | PDF (teks) | PDF scan |
|---|---|---|---|---|---|
| Struktur sel/tabel | **Ada** | Sebagian | Sebagian | Hilang (hanya posisi teks) | Hilang |
| Angka | **Numerik asli**, tanpa ambiguitas | Teks | Teks | Teks, **format ikut locale** | OCR, bisa salah baca |
| Hasil uji pada contoh | OK | OK | OK (via konversi) | OK, tetapi lihat di bawah | tidak diuji |
| Risiko | Rumus tanpa cache (ditangani: hitung ulang via LibreOffice) | Tata letak berubah | Perlu LibreOffice | Excel->PDF mengubah `16.550` menjadi `16,550` | Wajib verifikasi manual |

Bukti dari file contoh: saat `PO_MEROKE.xlsx` dikonversi ke PDF, angka berubah ke format Inggris
(`347,040,000`) sedangkan PO Kertopaten memakai format Indonesia (`205.675.000`). Parser sudah menangani
keduanya, tetapi ini contoh kerapuhan jalur PDF.

**Rekomendasi:** pakai file **asli**, jangan lewat PDF.
1. Meroke: `.xlsx` asli (paling andal).
2. Kertopaten: `.doc` -> `.docx` (batch: `convert --to docx`), lalu parse; sistem sudah melakukan konversi
   otomatis saat membaca `.doc`.
3. PDF hanya cadangan (teks via `pdftotext`; OCR otomatis bila PDF hasil scan).
4. Jangka panjang: minta dokumen PO berformat tetap (template Excel/Word dengan label baku: "Nomor PO",
   "Diambil", "JUMLAH"). Itu yang paling menekan error.

Semua format memakai **satu ekstraktor** (`extract.py`); hanya langkah dokumen->teks yang berbeda.

## Validasi (PO yang gagal tidak dijadwalkan dan dilaporkan)
Total harus sama dengan jumlah baris item; tanggal ambil wajib ada; nama hari (mis. "Jumat") harus cocok
dengan tanggalnya (peringatan); vendor harus dikenali; nomor PO ganda dengan data berbeda ditolak; PO
yang sudah lunas tidak bisa diubah diam-diam; satu file rusak tidak menghentikan batch.

## Pengingat
`lead_days = [7, 3, 1, 0]` hari sebelum tanggal bayar (jatuh di akhir pekan/libur -> dimajukan ke hari
kerja sebelumnya), lalu **TERLAMBAT** tiap hari sampai `mark-paid`. Kanal: konsol, email (SMTP), webhook
(Telegram/Slack/gateway WA). Rahasia lewat environment variable (`.env` dimuat otomatis oleh CLI dan skrip
harian); jangan menaruh password di `config.toml`. Jika **semua** kanal gagal, pengingat tidak dicatat dan
dicoba lagi; jika hanya sebagian gagal, pengingat sudah tercatat lewat kanal yang berhasil dan `remind`
mengembalikan exit code 1 agar terlihat di monitoring. Uji kanal dengan `python -m po_reminder test-notifier`.

## Logging & laporan
`logs/po_reminder.log` (rotasi), `reports/jadwal_pembayaran_<tanggal>.csv|xlsx` (seluruh jadwal, status,
tanggal lunas, dan alasan tiap penyesuaian), status di `data/po_reminder.db`. File yang sudah diproses
dipindahkan ke `arsip/` oleh `--archive` / skrip harian agar tidak di-parse ulang setiap hari.

## Keterbatasan yang diketahui
- Daftar hari libur nasional harus diisi manual tiap tahun.
- Perubahan `payment_days` atau `holidays` **tidak** otomatis mengubah jadwal lama; jalankan
  `reset-schedule --yes` lalu `ingest` ulang. `ingest` akan memberi peringatan bila termin tersimpan berbeda.
- Nomor PO Meroke tidak ada di dokumen, jadi dibuat otomatis `MEROKE-<tanggal PO>`; dua PO Meroke pada tanggal
  yang sama akan terdeteksi sebagai duplikat.
- Kertopaten memakai *rencana* diambil; bila pengambilan nyata bergeser, perbarui dokumen lalu `ingest` ulang
  (jadwal dihitung ulang otomatis).
- Parser tanggal hanya mengenal `DD Bulan YYYY`; nominal wajib berawalan `Rp` dan baris total memakai `=`.
  Pajak/diskon yang tidak masuk rincian item akan ditolak (aman, tetapi perlu koreksi manual).
- Folder `arsip/` adalah arsip, bukan input; jangan jalankan `ingest` ke folder itu.
- OCR belum diuji pada scan nyata.

## Otomatisasi harian (`run_daily.sh` / `run_daily.bat`)
Taruh PO baru di folder `inbox/`, skrip akan `ingest` lalu `remind --send`, dan mencatat ke
`logs/run_daily.log`. Kedua skrip otomatis memakai `.venv` bila tersedia, jika tidak memakai
`python`/`python3` di `PATH`.
- Rahasia: salin `.env.example` menjadi `.env` dan isi (`.env` sudah masuk `.gitignore`).
- `config.toml` hanya menyimpan **nama** variabel (`PO_SMTP_USER`, `PO_SMTP_PASSWORD`); password ada di `.env`.
  Uji dengan `python -m po_reminder test-notifier` sebelum mengandalkan email.
- Skrip harian menjalankan `ingest inbox/ --archive arsip`, jadi file yang berhasil diproses pindah ke
  `arsip/` dan tidak di-parse ulang. File yang gagal tetap di `inbox/` untuk dicoba lagi.
- Jika App Password pernah tersimpan di `config.toml` atau file lain, rotasi di Google Account lalu perbarui `.env`.
- Linux/Mac: `chmod +x run_daily.sh`, lalu cron `0 8 * * 1-5 /path/po_reminder_system/run_daily.sh`
- Windows: sudah didaftarkan sebagai tugas `PO_Reminder_Harian` (harian 08:00, *start when available*).
  Cek/uji: `schtasks /Query /TN PO_Reminder_Harian /V /FO LIST` dan `schtasks /Run /TN PO_Reminder_Harian`.
  Tanpa hak admin tugas berjalan hanya saat user login; lihat TUTORIAL bagian 10.
- Log rotasi ada di `logs/po_reminder.log`; `logs/run_daily.log` mencatat ringkasan tiap run.
