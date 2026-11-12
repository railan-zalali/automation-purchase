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

_DATE_RE = re.compile(r"(\d{1,2})\s*([A-Za-z]{3,10})\.?,?\s*(\d{4})")


def find_dates(text: str) -> list[tuple[date, int, int]]:
    """Semua tanggal 'D Bulan YYYY' valid dalam teks, beserta posisinya."""
    out = []
    for m in _DATE_RE.finditer(text):
        month = MONTHS.get(m.group(2).lower())
        if not month:
            continue
        try:
            out.append((date(int(m.group(3)), month, int(m.group(1))), m.start(), m.end()))
        except ValueError:
            continue
    return out


def parse_idr(raw: str) -> Decimal:
    """'205.675.000,-' / '347,040,000 ,-' / '347040000' -> Decimal. Rupiah tanpa pecahan."""
    s = re.sub(r"[Rr][Pp]\.?", "", raw)
    s = re.sub(r"\s*,-", "", s).strip().strip(".,")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):        # pemisah ribuan (titik ATAU koma)
        return Decimal(re.sub(r"[.,]", "", s))
    if re.fullmatch(r"\d+", s):
        return Decimal(s)
    if re.fullmatch(r"\d+[.,]\d{1,2}", s):              # pecahan sen
        return Decimal(s.replace(",", "."))
    raise ValueError(f"Format angka tidak dikenali: {raw!r}")


def weekday_warning(context: str, d: date) -> str | None:
    """Jika teks menyebut nama hari tepat sebelum tanggal dan tidak cocok -> peringatan."""
    m = re.search(r"([A-Za-z']+)\s*,?\s*(?:tgl\.?|tanggal)?\s*$", context, re.I)
    if m and (idx := DAYS.get(m.group(1).lower())) is not None and idx != d.weekday():
        return (f"Nama hari '{m.group(1)}' tidak cocok dengan {d.isoformat()} "
                f"({DAY_NAMES_ID[d.weekday()]}); periksa tanggal pengambilan.")
    return None
