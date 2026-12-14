"""Parsing angka rupiah & tanggal berbahasa Indonesia (juga toleran format Inggris)."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

MONTHS = {
    "januari": 1, "jan": 1, "februari": 2, "feb": 2, "pebruari": 2, "maret": 3, "mar": 3,
    "april": 4, "apr": 4, "mei": 5, "may": 5, "juni": 6, "jun": 6, "juli": 7, "jul": 7,
    "agustus": 8, "agu": 8, "agt": 8, "ags": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "oktober": 10, "okt": 10, "oct": 10, "november": 11, "nov": 11, "nopember": 11,
    "desember": 12, "des": 12, "dec": 12,
    # nama bulan Inggris yang berbeda ejaan
    "january": 1, "february": 2, "march": 3, "june": 6, "july": 7, "august": 8,
    "october": 10, "december": 12,
}
DAYS = {"senin": 0, "selasa": 1, "rabu": 2, "kamis": 3, "jumat": 4, "jum'at": 4, "jumaat": 4,
        "sabtu": 5, "minggu": 6, "ahad": 6}
DAY_NAMES_ID = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]

_DATE_TEXT_RE = re.compile(r"(\d{1,2})\s*([A-Za-z]{3,10})\.?,?\s*(\d{4})")
_DATE_NUM_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")


def find_dates(text: str) -> list[tuple[date, int, int]]:
    """Semua tanggal 'D Bulan YYYY' atau 'DD/MM/YYYY' / 'DD-MM-YYYY' valid dalam teks, beserta posisinya."""
    out: list[tuple[date, int, int]] = []
    for m in _DATE_TEXT_RE.finditer(text):
        month = MONTHS.get(m.group(2).lower())
        if not month:
            continue
        try:
            out.append((date(int(m.group(3)), month, int(m.group(1))), m.start(), m.end()))
        except ValueError:
            continue
    for m in _DATE_NUM_RE.finditer(text):
        try:
            out.append((date(int(m.group(3)), int(m.group(2)), int(m.group(1))), m.start(), m.end()))
        except ValueError:
            continue
    out.sort(key=lambda item: item[1])
    return out


def parse_idr(raw: str) -> Decimal:
    """'205.675.000,-' / '347,040,000 ,-' / '1.234.567,50' / '347040000' -> Decimal."""
    s = re.sub(r"[Rr][Pp]\.?", "", raw)
    s = re.sub(r"\s*,-", "", s).strip().strip(".,")
    if not s:
        raise ValueError(f"Format angka tidak dikenali: {raw!r}")
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d{1,2}", s):   # Indonesia: 1.234.567,50
        return Decimal(s.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d{1,3}(,\d{3})+\.\d{1,2}", s):   # Inggris: 1,234,567.50
        return Decimal(s.replace(",", ""))
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):         # pemisah ribuan (titik ATAU koma)
        return Decimal(re.sub(r"[.,]", "", s))
    if re.fullmatch(r"\d+", s):
        return Decimal(s)
    if re.fullmatch(r"\d+[.,]\d{1,2}", s):              # pecahan sen tanpa ribuan
        return Decimal(s.replace(",", "."))
    raise ValueError(f"Format angka tidak dikenali: {raw!r}")


def format_idr(amount: Decimal | int | float, with_prefix: bool = True) -> str:
    """Format nominal Rupiah gaya Indonesia: Rp 347.040.000 (atau dengan koma sen bila ada)."""
    d = Decimal(str(amount))
    if d == d.to_integral_value():
        num = f"{int(d):,}".replace(",", ".")
    else:
        whole, frac = f"{d:,.2f}".split(".")
        num = f"{whole.replace(',', '.')},{frac}"
    return f"Rp {num}" if with_prefix else num


def weekday_warning(context: str, d: date) -> str | None:
    """Jika teks menyebut nama hari tepat sebelum tanggal dan tidak cocok -> peringatan."""
    m = re.search(r"([A-Za-z']+)\s*,?\s*(?:tgl\.?|tanggal)?\s*$", context, re.I)
    if m and (idx := DAYS.get(m.group(1).lower())) is not None and idx != d.weekday():
        return (f"Nama hari '{m.group(1)}' tidak cocok dengan {d.isoformat()} "
                f"({DAY_NAMES_ID[d.weekday()]}); periksa tanggal pengambilan.")
    return None


_TERBILANG_SATUAN = [
    "", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan",
    "sepuluh", "sebelas",
]


def _terbilang_int(n: int) -> str:
    if n < 0:
        return "minus " + _terbilang_int(-n)
    if n < 12:
        return _TERBILANG_SATUAN[n]
    if n < 20:
        return f"{_terbilang_int(n - 10)} belas"
    if n < 100:
        q, r = divmod(n, 10)
        return f"{_terbilang_int(q)} puluh" + (f" {_terbilang_int(r)}" if r else "")
    if n < 200:
        r = n - 100
        return "seratus" + (f" {_terbilang_int(r)}" if r else "")
    if n < 1000:
        q, r = divmod(n, 100)
        return f"{_terbilang_int(q)} ratus" + (f" {_terbilang_int(r)}" if r else "")
    if n < 2000:
        r = n - 1000
        return "seribu" + (f" {_terbilang_int(r)}" if r else "")
    if n < 1_000_000:
        q, r = divmod(n, 1000)
        return f"{_terbilang_int(q)} ribu" + (f" {_terbilang_int(r)}" if r else "")
    if n < 1_000_000_000:
        q, r = divmod(n, 1_000_000)
        return f"{_terbilang_int(q)} juta" + (f" {_terbilang_int(r)}" if r else "")
    if n < 1_000_000_000_000:
        q, r = divmod(n, 1_000_000_000)
        return f"{_terbilang_int(q)} miliar" + (f" {_terbilang_int(r)}" if r else "")
    q, r = divmod(n, 1_000_000_000_000)
    return f"{_terbilang_int(q)} triliun" + (f" {_terbilang_int(r)}" if r else "")


def terbilang_idr(amount: Decimal | int | float) -> str:
    """Konversi nominal Rupiah ke teks terbilang Bahasa Indonesia (huruf awal kapital + 'rupiah')."""
    n = int(Decimal(str(amount)).quantize(Decimal("1")))
    words = "nol" if n == 0 else _terbilang_int(n)
    words = re.sub(r"\s+", " ", words).strip()
    return f"{words[0].upper()}{words[1:]} rupiah"
