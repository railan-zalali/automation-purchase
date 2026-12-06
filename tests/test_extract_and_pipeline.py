import copy
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from po_reminder.extract import extract_po, find_soffice
from po_reminder.ledger import Ledger
from po_reminder.models import ExtractionError
from po_reminder.service import ingest, load_config
from po_reminder.textutil import find_dates, parse_idr, weekday_warning

HAS_SOFFICE = bool(find_soffice())
try:
    import pdfplumber  # noqa: F401
    HAS_PDF = True
except ImportError:
    HAS_PDF = bool(shutil.which("pdftotext"))

requires_soffice = pytest.mark.skipif(not HAS_SOFFICE, reason="LibreOffice (soffice) tidak terpasang")
requires_pdf = pytest.mark.skipif(not HAS_PDF, reason="pdftotext/pdfplumber tidak terpasang")

FIX = Path(__file__).parent / "fixtures"
CFG = load_config(Path(__file__).parent.parent / "config.toml")
V = CFG["vendors"]


# ----------------------------------------------------------------- util angka & tanggal
@pytest.mark.parametrize("raw,exp", [
    ("205.675.000,-", 205675000), ("347,040,000 ,-", 347040000), ("347040000", 347040000),
    ("Rp 16.300,-", 16300), ("1.500", 1500), ("0", 0), ("7", 7),
])
def test_parse_idr(raw, exp):
    assert parse_idr(raw) == Decimal(exp)


@pytest.mark.parametrize("bad", ["abc", "12.34.56", ""])
def test_parse_idr_rejects(bad):
    with pytest.raises(ValueError):
        parse_idr(bad)


def test_dates():
    assert find_dates("Jumat, 6 November 2026")[0][0] == date(2026, 11, 6)
    assert find_dates("Tgl 02 November 2026")[0][0] == date(2026, 11, 2)
    assert find_dates("5 Nopember  2026")[0][0] == date(2026, 11, 5)
    assert find_dates("17 Agu 2026")[0][0] == date(2026, 8, 17)
    assert find_dates("31 Februari 2026") == []          # tanggal tidak valid ditolak
    assert find_dates("30 Oktober 26") == []             # tahun 2 digit tidak ditebak


def test_weekday_mismatch_warning():
    assert weekday_warning("Rabu, ", date(2026, 11, 6))            # 6 Nov 2026 = Jumat
    assert weekday_warning("Jumat, ", date(2026, 11, 6)) is None


# ----------------------------------------------------------------- ekstraksi data nyata, semua format
@pytest.mark.parametrize("fname,vendor,po_id,total,pickup", [
    ("PO_MEROKE_TGL_5_November_2026.xlsx", "meroke", "MEROKE-20261105", 347_040_000, date(2026, 11, 6)),
    pytest.param("PO_MEROKE_TGL_5_November_2026.pdf", "meroke", "MEROKE-20261105", 347_040_000, date(2026, 11, 6), marks=requires_pdf),
    pytest.param("sm-46_PO_KERTOPATEN.doc", "kertopaten", "46/TM/X/2026", 205_675_000, date(2026, 11, 2), marks=requires_soffice),
    pytest.param("sm-46_PO_KERTOPATEN.pdf", "kertopaten", "46/TM/X/2026", 205_675_000, date(2026, 11, 2), marks=requires_pdf),
])
def test_extract_real_files(fname, vendor, po_id, total, pickup):
    po = extract_po(FIX / fname, V)
    assert (po.vendor, po.po_id, po.total, po.pickup_date) == (vendor, po_id, Decimal(total), pickup)
    assert not [w for w in po.warnings if "tidak cocok" in w]      # nama hari konsisten dgn tanggal


@requires_soffice
def test_docx_conversion_path(tmp_path):
    from po_reminder.extract import soffice_convert
    docx = soffice_convert(FIX / "sm-46_PO_KERTOPATEN.doc", "docx", tmp_path)
    assert extract_po(docx, V).total == Decimal(205_675_000)


# ----------------------------------------------------------------- validasi / input bervariasi
def _mut_xlsx(tmp_path, name, mutate):
    p = tmp_path / name
    wb = openpyxl.load_workbook(FIX / "PO_MEROKE_TGL_5_November_2026.xlsx")
    mutate(wb.active)
    wb.save(p)       # openpyxl tidak menyimpan cache nilai -> sekaligus menguji hitung-ulang LibreOffice
    return p


@requires_soffice
def test_xlsx_without_cached_values_is_recalculated(tmp_path):
    p = _mut_xlsx(tmp_path, "PO_MEROKE_x.xlsx", lambda ws: None)
    po = extract_po(p, V)
    assert po.total == Decimal(347_040_000) and po.pickup_date == date(2026, 11, 6)


@requires_soffice
def test_xlsx_real_date_cell(tmp_path):
    def m(ws):
        ws["D16"] = date(2026, 11, 20)
    assert extract_po(_mut_xlsx(tmp_path, "PO_MEROKE_d.xlsx", m), V).pickup_date == date(2026, 11, 20)


@requires_soffice
def test_xlsx_total_mismatch_rejected(tmp_path):
    def m(ws):
        ws["Q13"] = 999        # total hardcode tidak cocok jumlah item
    with pytest.raises(ExtractionError, match="tidak sama"):
        extract_po(_mut_xlsx(tmp_path, "PO_MEROKE_m.xlsx", m), V)


@requires_soffice
def test_xlsx_missing_pickup_rejected(tmp_path):
    def m(ws):
        ws["A16"] = ws["D16"] = None
    with pytest.raises(ExtractionError, match="pengambilan"):
        extract_po(_mut_xlsx(tmp_path, "PO_MEROKE_n.xlsx", m), V)


@requires_soffice
def test_wrong_weekday_name_warns(tmp_path):
    def m(ws):
        ws["D16"] = "Rabu, 6 November 2026"
    po = extract_po(_mut_xlsx(tmp_path, "PO_MEROKE_w.xlsx", m), V)
    assert any("tidak cocok" in w for w in po.warnings)


def test_unknown_vendor_rejected(tmp_path):
    p = tmp_path / "po_lain.xlsx"
    wb = openpyxl.Workbook(); wb.active["A1"] = "halo"; wb.save(p)
    with pytest.raises(ExtractionError, match="Vendor"):
        extract_po(p, V)


# ----------------------------------------------------------------- pipeline + ledger
def _cfg(tmp_path):
    c = dict(CFG)
    return c


@requires_soffice
def test_pipeline_end_to_end_and_idempotent(tmp_path):
    led = Ledger(tmp_path / "t.db")
    inp = tmp_path / "in"; inp.mkdir()
    for f in ("PO_MEROKE_TGL_5_November_2026.xlsx", "sm-46_PO_KERTOPATEN.doc"):
        shutil.copy(FIX / f, inp / f)
    r1 = ingest([inp], led, CFG)
    got = {p.vendor: (p.pay_date, p.total) for p in r1.scheduled}
    assert got["meroke"] == (date(2026, 12, 7), Decimal(347_040_000))
    assert got["kertopaten"] == (date(2026, 12, 17), Decimal(205_675_000))
    r2 = ingest([inp], led, CFG)                      # jalankan ulang: tidak ada perubahan
    assert not r2.scheduled and len(r2.unchanged) == 2 and len(led.all()) == 2


@requires_soffice
def test_new_po_avoids_ledger_dates(tmp_path):
    led = Ledger(tmp_path / "t.db")
    ingest([FIX / "PO_MEROKE_TGL_5_November_2026.xlsx"], led, CFG)           # bayar 7 Des
    # PO Meroke kedua dgn tenggat Minggu->Senin yang sama
    def m(ws):
        ws["D16"] = "Jumat, 6 November 2026"; ws["P16"] = "Bandung, 6 November 2026"
    p = _mut_xlsx(tmp_path, "PO_MEROKE_kedua.xlsx", m)
    r = ingest([p], led, CFG)
    assert r.scheduled[0].pay_date == date(2026, 12, 8)
    assert "Bentrok" in " ".join(r.scheduled[0].adjustments)


@requires_soffice
def test_changed_po_rescheduled_and_paid_protected(tmp_path):
    led = Ledger(tmp_path / "t.db")
    ingest([FIX / "PO_MEROKE_TGL_5_November_2026.xlsx"], led, CFG)
    def m(ws):
        ws["D16"] = "Selasa, 10 November 2026"
    p = _mut_xlsx(tmp_path, "PO_MEROKE_TGL_5_November_2026.xlsx", m)
    r = ingest([p], led, CFG)                          # tgl ambil berubah -> jadwal ulang
    assert r.scheduled[0].pay_date == date(2026, 12, 10)
    led.mark_paid("MEROKE-20261105")
    def m2(ws):
        ws["D16"] = "Rabu, 11 November 2026"
    r = ingest([_mut_xlsx(tmp_path, "PO_MEROKE_TGL_5_November_2026.xlsx", m2)], led, CFG)
    assert r.failed and "LUNAS" in r.failed[0][1]


@requires_soffice
def test_bad_file_does_not_stop_batch(tmp_path):
    led = Ledger(tmp_path / "t.db")
    inp = tmp_path / "in"; inp.mkdir()
    (inp / "PO_MEROKE_rusak.xlsx").write_bytes(b"bukan xlsx")
    shutil.copy(FIX / "sm-46_PO_KERTOPATEN.doc", inp)
    r = ingest([inp], led, CFG)
    assert len(r.failed) == 1 and len(r.scheduled) == 1
    assert [p.name for p in r.processed_files] == ["sm-46_PO_KERTOPATEN.doc"]


@requires_soffice
def test_ingest_warns_when_already_past_due(tmp_path):
    led = Ledger(tmp_path / "t.db")
    def m(ws):
        ws["D16"] = "Senin, 5 Januari 2026"          # tenggat 4 Feb 2026, sudah lewat
    p = _mut_xlsx(tmp_path, "PO_MEROKE_lama.xlsx", m)
    r = ingest([p], led, CFG, today=date(2026, 11, 12))
    assert r.scheduled and any("melewati" in w for _, w in r.warnings)


def test_ingest_warns_when_terms_change(tmp_path):
    led = Ledger(tmp_path / "t.db")
    ingest([FIX / "PO_MEROKE_TGL_5_November_2026.xlsx"], led, CFG)
    cfg2 = copy.deepcopy(CFG)
    cfg2["vendors"]["meroke"]["payment_days"] = 31
    r = ingest([FIX / "PO_MEROKE_TGL_5_November_2026.xlsx"], led, cfg2)
    assert any("Termin" in w for _, w in r.warnings)
