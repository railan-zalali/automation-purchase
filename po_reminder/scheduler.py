"""Engine penjadwalan tanggal pembayaran (fungsi murni, tanpa I/O -> mudah diuji).

Aturan:
 1. tenggat = tanggal_ambil + N hari (N per vendor)
 2. Sabtu/Minggu -> digeser MAJU ke Senin berikutnya (Sabtu +2, Minggu +1). Hari libur dilewati.
 3. Maksimal `max_per_day` pembayaran per hari (default 1). Bentrok -> yang tenggat awalnya
    lebih belakang (lalu tanggal ambil, lalu no. PO) digeser ke hari kerja berikutnya yang kosong.
 Hasil tidak pernah lebih awal dari tenggat asli.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date, timedelta

from .models import Payment, PurchaseOrder
from .textutil import DAY_NAMES_ID


def is_business_day(d: date, holidays: frozenset[date] = frozenset()) -> bool:
    return d.weekday() < 5 and d not in holidays


def on_or_after_business_day(d: date, holidays: frozenset[date] = frozenset()) -> date:
    while not is_business_day(d, holidays):
        d += timedelta(days=1)
    return d


def next_business_day(d: date, holidays: frozenset[date] = frozenset()) -> date:
    return on_or_after_business_day(d + timedelta(days=1), holidays)


def previous_business_day(d: date, holidays: frozenset[date] = frozenset()) -> date:
    """Hari kerja pada atau sebelum d (dipakai untuk memajukan tanggal pengingat)."""
    while not is_business_day(d, holidays):
        d -= timedelta(days=1)
    return d


def compute_raw_due(pickup: date, days: int) -> date:
    return pickup + timedelta(days=days)


def adjust_deadline(raw: date, holidays: frozenset[date] = frozenset()) -> tuple[date, list[str]]:
    """Aturan 2: akhir pekan -> Senin; libur -> hari kerja berikutnya."""
    notes: list[str] = []
    d = raw
    if d.weekday() == 5:
        d += timedelta(days=2)
        notes.append(f"Jatuh hari Sabtu ({raw.isoformat()}) -> digeser ke Senin")
    elif d.weekday() == 6:
        d += timedelta(days=1)
        notes.append(f"Jatuh hari Minggu ({raw.isoformat()}) -> digeser ke Senin")
    nd = on_or_after_business_day(d, holidays)
    if nd != d:
        notes.append(f"{d.isoformat()} hari libur -> digeser ke {nd.isoformat()}")
    return nd, notes


def schedule(orders: Iterable[PurchaseOrder], payment_days: dict[str, int],
             holidays: frozenset[date] = frozenset(),
             occupied: Iterable[date] | Mapping[date, int] = (),
             max_per_day: int = 1) -> list[Payment]:
    """Jadwalkan semua PO. `occupied` = tanggal bayar yang sudah terpakai (dari ledger).

    `occupied` dapat berupa Mapping[date, int] (mis. Counter dari Ledger) atau Iterable[date].
    `max_per_day` = batas pembayaran per hari (default 1). Naikkan bila satu pembayaran
    per hari membuat PO melewati termin kontraktual.
    """
    max_per_day = max(1, int(max_per_day))
    if isinstance(occupied, Mapping):
        taken: dict[date, int] = {d: int(c) for d, c in occupied.items() if int(c) > 0}
    else:
        taken = dict(Counter(occupied))

    prepared = []
    for po in orders:
        raw = compute_raw_due(po.pickup_date, payment_days[po.vendor])
        prepared.append((raw, po.pickup_date, po.po_id, po))
    prepared.sort(key=lambda t: t[:3])              # deterministik, tidak bergantung urutan input

    out: list[Payment] = []
    for raw, _, _, po in prepared:
        d, notes = adjust_deadline(raw, holidays)
        while taken.get(d, 0) >= max_per_day:
            nd = next_business_day(d, holidays)
            notes.append(f"Bentrok dengan pembayaran lain pada {d.isoformat()} "
                         f"({DAY_NAMES_ID[d.weekday()]}) -> digeser ke {nd.isoformat()}")
            d = nd
        taken[d] = taken.get(d, 0) + 1
        out.append(Payment(po.po_id, po.vendor, po.total, po.pickup_date, raw, d, notes,
                           po.source_file, warnings=list(po.warnings)))
    return out
