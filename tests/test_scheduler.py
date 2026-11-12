import itertools
import random
from datetime import date, timedelta
from decimal import Decimal

import pytest

from po_reminder.models import PurchaseOrder
from po_reminder.scheduler import (adjust_deadline, compute_raw_due, is_business_day,
                                   next_business_day, schedule)

DAYS = {"kertopaten": 45, "meroke": 30}


def po(po_id, vendor, pickup, total=1_000_000):
    return PurchaseOrder(po_id, vendor, Decimal(total), pickup, "x")


# ----------------------------------------------------------------- aturan hitung tenggat
@pytest.mark.parametrize("pickup,days,expected", [
    (date(2026, 11, 6), 30, date(2026, 12, 6)),    # Meroke, data nyata
    (date(2026, 11, 2), 45, date(2026, 12, 17)),   # Kertopaten, data nyata
    (date(2026, 1, 31), 30, date(2026, 3, 2)),     # lintas bulan pendek
    (date(2026, 12, 20), 45, date(2027, 2, 3)),    # lintas tahun
    (date(2028, 1, 15), 45, date(2028, 2, 29)),    # tahun kabisat
    (date(2028, 2, 1), 30, date(2028, 3, 2)),
])
def test_raw_due(pickup, days, expected):
    assert compute_raw_due(pickup, days) == expected


# ----------------------------------------------------------------- akhir pekan
def test_saturday_moves_to_monday():
    d, notes = adjust_deadline(date(2026, 12, 5))      # Sabtu
    assert d == date(2026, 12, 7) and d.weekday() == 0 and "Sabtu" in notes[0]


def test_sunday_moves_to_monday():
    d, notes = adjust_deadline(date(2026, 12, 6))      # Minggu
    assert d == date(2026, 12, 7) and "Minggu" in notes[0]


@pytest.mark.parametrize("d", [date(2026, 12, 7), date(2026, 12, 11), date(2026, 12, 9)])
def test_weekday_untouched(d):
    assert adjust_deadline(d) == (d, [])


def test_weekend_rule_exhaustive_2026_2030():
    """Semua tanggal 2026-2030: hasil selalu hari kerja, tidak pernah lebih awal, maks +2 hari,
    dan hari kerja tidak berubah."""
    d = date(2026, 1, 1)
    while d <= date(2030, 12, 31):
        out, _ = adjust_deadline(d)
        assert out.weekday() < 5
        assert 0 <= (out - d).days <= 2
        if d.weekday() < 5:
            assert out == d
        else:
            assert out.weekday() == 0
        d += timedelta(days=1)


def test_holiday_skipped():
    hol = frozenset({date(2026, 12, 25)})              # Jumat libur
    d, notes = adjust_deadline(date(2026, 12, 25), hol)
    assert d == date(2026, 12, 28)
    # Sabtu 26 -> Senin 28 ; Minggu 27 -> Senin 28
    assert adjust_deadline(date(2026, 12, 26), hol)[0] == date(2026, 12, 28)
    # Senin libur setelah akhir pekan -> Selasa
    hol2 = frozenset({date(2026, 12, 7)})
    assert adjust_deadline(date(2026, 12, 6), hol2)[0] == date(2026, 12, 8)


# ----------------------------------------------------------------- data nyata
def test_real_sample_orders():
    pays = schedule([po("MEROKE-1", "meroke", date(2026, 11, 6)),
                     po("46/TM/X/2026", "kertopaten", date(2026, 11, 2))], DAYS)
    by = {p.po_id: p for p in pays}
    assert by["MEROKE-1"].raw_due == date(2026, 12, 6)
    assert by["MEROKE-1"].pay_date == date(2026, 12, 7)
    assert by["46/TM/X/2026"].pay_date == date(2026, 12, 17)
    assert not by["46/TM/X/2026"].adjustments


# ----------------------------------------------------------------- bentrok
def test_two_same_day_second_moves_next_business_day():
    a = po("A", "meroke", date(2026, 11, 2))           # 2 Des (Rabu)
    b = po("B", "meroke", date(2026, 11, 2))
    pays = schedule([b, a], DAYS)                      # urutan input dibalik, hasil tetap deterministik
    assert [(p.po_id, p.pay_date) for p in pays] == [("A", date(2026, 12, 2)), ("B", date(2026, 12, 3))]
    assert "Bentrok" in pays[1].adjustments[0]


def test_max_per_day_allows_same_day():
    a = po("A", "meroke", date(2026, 11, 2))           # 2 Des
    b = po("B", "meroke", date(2026, 11, 2))           # 2 Des
    pays = {p.po_id: p.pay_date for p in schedule([a, b], DAYS, max_per_day=2)}
    assert pays == {"A": date(2026, 12, 2), "B": date(2026, 12, 2)}


def test_collision_on_friday_skips_weekend():
    a = po("A", "meroke", date(2026, 11, 6))           # tenggat Minggu 6 Des
    b = po("B", "meroke", date(2026, 11, 4))           # tenggat Jumat 4 Des
    c = po("C", "meroke", date(2026, 11, 4))           # tenggat Jumat 4 Des (kembar B)
    pays = {p.po_id: p.pay_date for p in schedule([a, b, c], DAYS)}
    assert pays["B"] == date(2026, 12, 4)              # Jumat
    assert pays["C"] == date(2026, 12, 7)              # bentrok Jumat -> lompati Sabtu/Minggu -> Senin
    assert pays["A"] == date(2026, 12, 8)              # Minggu->Senin sudah terisi C -> Selasa
    assert len(set(pays.values())) == 3


def test_weekend_shift_collides_with_natural_monday():
    sun = po("SUN", "meroke", date(2026, 11, 6))       # tenggat Minggu 6 Des
    mon = po("MON", "meroke", date(2026, 11, 7))       # tenggat Senin 7 Des
    pays = {p.po_id: p.pay_date for p in schedule([mon, sun], DAYS)}
    assert pays["SUN"] == date(2026, 12, 7)            # tenggat awal lebih dulu -> dapat Senin
    assert pays["MON"] == date(2026, 12, 8)


def test_cross_vendor_collision():
    k = po("K", "kertopaten", date(2026, 11, 2))       # 17 Des
    m = po("M", "meroke", date(2026, 11, 17))          # 17 Des
    pays = {p.po_id: p.pay_date for p in schedule([k, m], DAYS)}
    assert pays["K"] == date(2026, 12, 17) and pays["M"] == date(2026, 12, 18)


def test_occupied_from_ledger_respected():
    pays = schedule([po("A", "meroke", date(2026, 11, 2))], DAYS,
                    occupied=[date(2026, 12, 2), date(2026, 12, 3)])
    assert pays[0].pay_date == date(2026, 12, 4)


def test_collision_pushes_across_holiday():
    hol = frozenset({date(2026, 12, 25)})
    a = po("A", "kertopaten", date(2026, 11, 10))      # 25 Des (libur) -> 28 Des
    b = po("B", "kertopaten", date(2026, 11, 13))      # 28 Des
    pays = {p.po_id: p.pay_date for p in schedule([a, b], DAYS, hol)}
    assert pays["A"] == date(2026, 12, 28) and pays["B"] == date(2026, 12, 29)


def test_large_random_batches_invariants():
    """Fuzz: 500 batch acak. Invarian: tanggal unik, hari kerja, tidak lebih awal dari tenggat,
    dan deterministik terhadap urutan input."""
    rnd = random.Random(42)
    hol = frozenset({date(2026, 12, 25), date(2027, 1, 1)})
    for _ in range(500):
        n = rnd.randint(1, 25)
        orders = [po(f"P{i:02d}", rnd.choice(list(DAYS)), date(2026, 10, 1) + timedelta(days=rnd.randint(0, 40)))
                  for i in range(n)]
        pays = schedule(orders, DAYS, hol)
        dates = [p.pay_date for p in pays]
        assert len(dates) == len(set(dates)) == n
        for p in pays:
            assert is_business_day(p.pay_date, hol)
            assert p.pay_date >= p.raw_due
            assert p.raw_due == p.pickup_date + timedelta(days=DAYS[p.vendor])
        shuffled = orders[:]
        rnd.shuffle(shuffled)
        assert {p.po_id: p.pay_date for p in schedule(shuffled, DAYS, hol)} == {p.po_id: p.pay_date for p in pays}


def test_next_business_day_helper():
    assert next_business_day(date(2026, 12, 4)) == date(2026, 12, 7)   # Jumat -> Senin
    assert next_business_day(date(2026, 12, 7)) == date(2026, 12, 8)
