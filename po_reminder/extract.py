"""Pembaca dokumen (xlsx / doc / docx / pdf) -> teks baris, lalu SATU ekstraktor field bersama.

Hanya langkah "dokumen -> teks" yang berbeda per format; aturan ekstraksi (total, tanggal ambil,
validasi) berada di satu tempat agar mudah dirawat.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .models import ExtractionError, PurchaseOrder
from .textutil import DAYS, find_dates, parse_idr, weekday_warning

log = logging.getLogger(__name__)
SUPPORTED = {".xlsx", ".xlsm", ".doc", ".docx", ".pdf"}


# ----------------------------------------------------------------------------- konversi batch
def find_soffice() -> str | None:
    """Cari LibreOffice di PATH, lalu di lokasi instalasi umum (Windows/macOS)."""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if exe:
        return exe
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "LibreOffice/program/soffice.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "LibreOffice/program/soffice.exe",
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
        Path("/usr/lib/libreoffice/program/soffice"),
    ]
    return next((str(c) for c in candidates if c.exists()), None)


def soffice_convert(src: Path, fmt: str, outdir: Path) -> Path:
    """Konversi via LibreOffice headless (profil terpisah agar aman dijalankan paralel/cron)."""
    exe = find_soffice()
    if not exe:
        raise ExtractionError("LibreOffice (soffice) tidak ditemukan; dibutuhkan untuk .doc / konversi.")
    outdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as prof:
        cmd = [exe, f"-env:UserInstallation={Path(prof).as_uri()}", "--headless",
               "--convert-to", fmt, "--outdir", str(outdir), str(src)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    out = outdir / (src.stem + "." + fmt.split(":")[0])
    if r.returncode != 0 or not out.exists():
        detail = r.stderr.strip() or r.stdout.strip() or f"exit code {r.returncode}"
        raise ExtractionError(f"Konversi {src.name} -> {fmt} gagal: {detail}")
    return out


# ----------------------------------------------------------------------------- dokumen -> teks
def _cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        v = v.date()
    if isinstance(v, date):
        return f"{v.day} {['', 'Januari','Februari','Maret','April','Mei','Juni','Juli','Agustus','September','Oktober','November','Desember'][v.month]} {v.year}"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _xlsx_rows(path: Path, data_only=True) -> tuple[list[str], bool]:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=data_only)
    wf = openpyxl.load_workbook(path, data_only=False) if data_only else None
    try:
        rows, missing_cache = [], False
        for ws in wb.worksheets:
            for r in ws.iter_rows():
                cells = []
                for c in r:
                    if c.value is None and wf is not None:
                        f = wf[ws.title][c.coordinate].value
                        if isinstance(f, str) and f.startswith("="):
                            missing_cache = True  # formula belum pernah dihitung (file dibuat oleh skrip)
                    t = _cell_text(c.value)
                    if t:
                        cells.append(t)
                if cells:
                    rows.append(" ".join(cells))
        return rows, missing_cache
    finally:
        wb.close()
        if wf is not None:
            wf.close()


def read_xlsx(path: Path) -> str:
    rows, missing = _xlsx_rows(path)
    if missing:  # hitung ulang rumus lewat LibreOffice, lalu baca nilai hasil
        log.warning("%s: rumus tanpa nilai cache, menghitung ulang via LibreOffice", path.name)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "in" / path.name
            tmp.parent.mkdir()
            shutil.copy(path, tmp)
            rc = soffice_convert(tmp, "xlsx", Path(td) / "out")
            rows, missing = _xlsx_rows(rc)
            if missing:
                raise ExtractionError(f"{path.name}: nilai rumus tidak bisa dihitung.")
    return "\n".join(rows)


def read_docx(path: Path) -> str:
    import docx
    d = docx.Document(str(path))
    lines = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            lines.append(" ".join(c.text.strip() for c in row.cells))
    return "\n".join(lines)


def read_doc(path: Path) -> str:
    """.doc (biner lama) -> .docx via LibreOffice -> teks. Cadangan: konversi langsung ke txt."""
    with tempfile.TemporaryDirectory() as td:
        try:
            text = read_docx(soffice_convert(path, "docx", Path(td)))
            if len(text.strip()) > 20:
                return text
        except ExtractionError:
            pass
        txt = soffice_convert(path, "txt:Text", Path(td))
        return txt.read_text(errors="replace")


def read_pdf(path: Path) -> str:
    """PDF dengan text layer -> pdftotext; jika kosong (hasil scan) -> OCR (tesseract)."""
    text = ""
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60)
        if r.returncode == 0:
            text = r.stdout
        else:
            log.warning("%s: pdftotext gagal (exit %d): %s", path.name, r.returncode, r.stderr.strip())
    else:
        try:
            import pdfplumber
        except ImportError:
            raise ExtractionError(
                f"{path.name}: pdftotext dan pdfplumber tidak tersedia untuk membaca PDF."
            ) from None
        with pdfplumber.open(path) as pdf:
            text = "\n".join((p.extract_text(layout=True) or "") for p in pdf.pages)
    if len(re.sub(r"\s", "", text)) >= 30:
        return text
    log.warning("%s: tidak ada text layer, memakai OCR (akurasi lebih rendah, WAJIB diperiksa manual)", path.name)
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        raise ExtractionError(f"{path.name}: PDF hasil scan tetapi pdftoppm/tesseract tidak tersedia.")
    with tempfile.TemporaryDirectory() as td:
        prefix = str(Path(td) / "p")
        subprocess.run(["pdftoppm", "-r", "300", "-png", str(path), prefix], check=True, timeout=120)
        out = []
        for img in sorted(Path(td).glob("p*.png")):
            tr = subprocess.run(["tesseract", str(img), "-", "--psm", "6"],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=120)
            if tr.returncode != 0:
                raise ExtractionError(f"{path.name}: OCR gagal ({tr.stderr.strip()}).")
            out.append(tr.stdout)
        return "\n".join(out)


def read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        return read_xlsx(path)
    if ext == ".docx":
        return read_docx(path)
    if ext == ".doc":
        return read_doc(path)
    if ext == ".pdf":
        return read_pdf(path)
    raise ExtractionError(f"Format tidak didukung: {path.suffix}")


# ----------------------------------------------------------------------------- ekstraksi field
_AMOUNT = re.compile(r"Rp\.?\s*(\d[\d.,]*\d|\d)")


def detect_vendor(path: Path, text: str, vendors: dict) -> str:
    def hits(hay: str) -> set[str]:
        hay = hay.lower()
        return {v for v, c in vendors.items() if any(k.lower() in hay for k in c["keywords"])}
    for hay in (path.name, text):                    # nama file didahulukan, lalu isi dokumen
        h = hits(hay)
        if len(h) == 1:
            return h.pop()
        if len(h) > 1:
            raise ExtractionError(f"Vendor ambigu ({', '.join(sorted(h))}) pada {path.name}.")
    raise ExtractionError(f"Vendor tidak dikenali pada {path.name} (tidak ada kata kunci cocok).")


def extract_po(path: Path, vendors: dict) -> PurchaseOrder:
    text = read_text(path)
    vendor = detect_vendor(path, text, vendors)
    warnings: list[str] = []
    lines = [l for l in text.splitlines() if l.strip()]

    # --- total nilai PO: utamakan baris berlabel "Grand Total" / "Total"; jika tidak ada, "JUMLAH".
    # Baris "= Rp x" lain dianggap item.
    grand_totals: list[Decimal] = []
    totals: list[Decimal] = []
    jumlahs: list[Decimal] = []
    items: list[Decimal] = []
    for l in lines:
        m = list(_AMOUNT.finditer(l))
        if not m or "=" not in l:
            continue
        amt = parse_idr(m[-1].group(1))
        if re.search(r"\bgrand\s+total\b", l, re.I):
            grand_totals.append(amt)
        elif re.search(r"\bsub\s*total\b", l, re.I):
            # Subtotal jangan dijumlahkan ke total jika ada Grand Total/Total
            continue
        elif re.search(r"\btotal\b", l, re.I):
            totals.append(amt)
        elif re.search(r"\bjumlah\b", l, re.I):
            jumlahs.append(amt)
        else:
            items.append(amt)

    total: Decimal | None = None
    if grand_totals:
        total = grand_totals[-1]
        items += jumlahs
    elif totals:
        # Jika ada >1 baris Total (mis. multi-bagian vs ringkasan), cek apakah baris terakhir
        # sama dengan jumlah item; jika tidak, fallback ke jumlah seluruh totals.
        item_sum = sum(items + jumlahs, Decimal(0))
        if len(totals) > 1 and totals[-1] == item_sum:
            total = totals[-1]
        else:
            total = sum(totals, Decimal(0))
        items += jumlahs                    # "JUMLAH" di sini adalah kolom kuantitas, bukan total
    elif jumlahs:
        total = sum(jumlahs, Decimal(0))
    else:
        for i, amt in enumerate(items):
            if amt > 0 and amt == sum(items[:i] + items[i + 1:], Decimal(0)):
                total = amt
                del items[i]
                break
    if total is None:
        raise ExtractionError(f"{path.name}: baris 'JUMLAH ... = Rp ...' tidak ditemukan.")
    if items:
        if sum(items, Decimal(0)) != total:
            raise ExtractionError(
                f"{path.name}: total {total:,} tidak sama dengan jumlah item {sum(items, Decimal(0)):,}.")
    else:
        warnings.append("Tidak ada baris item untuk validasi silang total.")
    if total <= 0:
        raise ExtractionError(f"{path.name}: total PO tidak valid ({total}).")

    # --- tanggal pengambilan: tanggal pertama setelah kata 'diambil'
    pickup = None
    for m in re.finditer(r"diambil", text, re.I):
        window = text[m.end(): m.end() + 120]
        ds = find_dates(window)
        if ds:
            pickup = ds[0][0]
            w = weekday_warning(window[: ds[0][1]], pickup)
            if w:
                warnings.append(w)
            break
    if pickup is None:
        raise ExtractionError(f"{path.name}: tanggal pengambilan ('diambil ...') tidak ditemukan.")

    # --- nomor PO: "Nomor PO. : 46/TM/X/2026"; jika tak ada -> VENDOR-tanggal PO
    m = re.search(r"Nomor\s*PO\.?\s*:?\s*([\w/.\-]+)", text, re.I)
    if m:
        po_id = m.group(1).strip(".")
    else:
        po_date = None
        for c in re.finditer(r"([A-Za-z]+)\s*,\s*(\d{1,2}\s*[A-Za-z]+\s*\d{4})", text):
            if c.group(1).lower() not in DAYS and (ds := find_dates(c.group(2))):
                po_date = ds[0][0]
                break
        po_id = f"{vendor.upper()}-{po_date:%Y%m%d}" if po_date else f"{vendor.upper()}-{path.stem}"
        warnings.append(f"Nomor PO tidak ada di dokumen; dibuat otomatis: {po_id}")

    log.info("Ekstraksi %s: vendor=%s po=%s total=%s ambil=%s", path.name, vendor, po_id, f"{total:,}", pickup)
    return PurchaseOrder(po_id, vendor, total, pickup, path.name, tuple(warnings))
