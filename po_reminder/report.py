"""Pelaporan jadwal pembayaran: tabel konsol, CSV, dan XLSX multi-sheet."""
from __future__ import annotations

import csv
import logging
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from .models import Payment
from .textutil import DAY_NAMES_ID

log = logging.getLogger(__name__)

HEADERS = ["No", "Vendor", "No. PO", "File", "Tgl Ambil", "Tenggat Awal", "Tgl Bayar", "Hari",
           "Total (Rp)", "Status", "Tgl Lunas", "Ref. Bayar", "Penyesuaian"]


def _rows(pays: list[Payment]):
    for i, p in enumerate(sorted(pays, key=lambda x: (x.pay_date, x.po_id)), 1):
        yield [i, p.vendor.title(), p.po_id, p.source_file, p.pickup_date, p.raw_due, p.pay_date,
               DAY_NAMES_ID[p.pay_date.weekday()], p.total, p.status,
               p.paid_at[:10] if p.paid_at else "-", p.payment_ref or "-",
               " | ".join(p.adjustments) or "-"]


def console_table(pays: list[Payment]) -> str:
    lines = [f"{'Vendor':<11}{'No. PO':<16}{'Ambil':<12}{'Tenggat':<12}{'BAYAR':<12}{'Hari':<8}{'Status':<10}{'Total (Rp)':>16}  Catatan"]
    for p in sorted(pays, key=lambda x: (x.pay_date, x.po_id)):
        lines.append(f"{p.vendor.title():<11}{p.po_id:<16}{p.pickup_date.isoformat():<12}{p.raw_due.isoformat():<12}"
                     f"{p.pay_date.isoformat():<12}{DAY_NAMES_ID[p.pay_date.weekday()]:<8}{p.status:<10}{p.total:>16,.0f}  "
                     f"{'; '.join(p.adjustments)}")
    return "\n".join(lines)


def _to_excel_num(val: Decimal) -> int | float:
    return int(val) if val == val.to_integral_value() else float(val)


def write_reports(pays: list[Payment], outdir: str | Path,
                  today: date) -> tuple[Path | None, Path | None]:
    """Tulis CSV + XLSX multi-sheet (Jadwal, Ringkasan Vendor, Cashflow Bulanan).

    File yang sedang dibuka di Excel tidak boleh menggagalkan run.
    """
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    csv_path = outdir / f"jadwal_pembayaran_{today.isoformat()}.csv"
    xlsx_path = csv_path.with_suffix(".xlsx")
    rows = list(_rows(pays))
    try:
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(HEADERS)
            w.writerows([[c.isoformat() if isinstance(c, date) else c for c in r] for r in rows])
    except OSError as e:
        log.warning("Laporan CSV gagal ditulis: %s", e)
        csv_path = None

    wb = openpyxl.Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="102A23")
    paid_fill = PatternFill("solid", fgColor="ECFDF5")
    paid_font = Font(color="059669", bold=True)
    overdue_fill = PatternFill("solid", fgColor="FEF2F2")
    overdue_font = Font(color="DC2626", bold=True)
    due_today_fill = PatternFill("solid", fgColor="FFFBEB")
    due_today_font = Font(color="D97706", bold=True)

    # -------------------------------------------------------------- Sheet 1: Jadwal Pembayaran
    ws = wb.active
    ws.title = "Jadwal Pembayaran"
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(vertical="center")

    for r in rows:
        ws.append(r)

    for row in ws.iter_rows(min_row=2):
        for c in row:
            if isinstance(c.value, date):
                c.number_format = "yyyy-mm-dd"
        num_val = row[8].value
        row[8].value = _to_excel_num(num_val) if isinstance(num_val, Decimal) else num_val
        row[8].number_format = "#,##0"
        status_cell = row[9]
        pay_dt = row[6].value
        if status_cell.value == "paid":
            status_cell.fill = paid_fill
            status_cell.font = paid_font
        elif status_cell.value == "scheduled" and isinstance(pay_dt, date):
            if pay_dt < today:
                status_cell.value = "overdue"
                status_cell.fill = overdue_fill
                status_cell.font = overdue_font
            elif pay_dt == today:
                status_cell.fill = due_today_fill
                status_cell.font = due_today_font

    n = len(rows)
    if n:
        ws.auto_filter.ref = f"A1:M{n + 1}"
    ws.append([])
    ws.append(["", "", "", "", "", "", "", "TOTAL", f"=SUM(I2:I{n + 1})" if n else 0])
    ws.cell(ws.max_row, 9).number_format = "#,##0"
    ws.cell(ws.max_row, 8).font = ws.cell(ws.max_row, 9).font = Font(bold=True)
    for col, wd in zip("ABCDEFGHIJKLM", (5, 13, 18, 32, 12, 13, 12, 9, 18, 12, 12, 18, 60)):
        ws.column_dimensions[col].width = wd
    ws.freeze_panes = "A2"

    # -------------------------------------------------------------- Sheet 2: Ringkasan Vendor
    ws_v = wb.create_sheet("Ringkasan Vendor")
    v_headers = ["Vendor", "Total PO", "Terjadwal", "Terlambat", "Lunas",
                 "Nilai Terjadwal (Rp)", "Nilai Lunas (Rp)", "Total Nilai (Rp)"]
    ws_v.append(v_headers)
    for c in ws_v[1]:
        c.font = header_font
        c.fill = header_fill

    by_vendor: dict[str, dict] = defaultdict(lambda: {
        "count": 0, "sched": 0, "overdue": 0, "paid": 0,
        "sched_amt": Decimal(0), "paid_amt": Decimal(0), "total_amt": Decimal(0),
    })
    for p in pays:
        st = by_vendor[p.vendor.title()]
        st["count"] += 1
        st["total_amt"] += p.total
        if p.status == "paid":
            st["paid"] += 1
            st["paid_amt"] += p.total
        else:
            st["sched"] += 1
            st["sched_amt"] += p.total
            if p.pay_date < today:
                st["overdue"] += 1

    for vname in sorted(by_vendor):
        st = by_vendor[vname]
        ws_v.append([vname, st["count"], st["sched"], st["overdue"], st["paid"],
                     _to_excel_num(st["sched_amt"]), _to_excel_num(st["paid_amt"]),
                     _to_excel_num(st["total_amt"])])
    for row in ws_v.iter_rows(min_row=2):
        for idx in (5, 6, 7):
            row[idx].number_format = "#,##0"
    for col, wd in zip("ABCDEFGH", (18, 10, 11, 11, 10, 22, 20, 20)):
        ws_v.column_dimensions[col].width = wd
    ws_v.freeze_panes = "A2"

    # -------------------------------------------------------------- Sheet 3: Cashflow Bulanan
    ws_m = wb.create_sheet("Cashflow Bulanan")
    m_headers = ["Bulan", "Jumlah PO", "Belum Lunas (Rp)", "Sudah Lunas (Rp)", "Total Kas Keluar (Rp)"]
    ws_m.append(m_headers)
    for c in ws_m[1]:
        c.font = header_font
        c.fill = header_fill

    by_month: dict[str, dict] = defaultdict(lambda: {
        "count": 0, "sched_amt": Decimal(0), "paid_amt": Decimal(0), "total_amt": Decimal(0),
    })
    for p in pays:
        ym = p.pay_date.strftime("%Y-%m")
        m = by_month[ym]
        m["count"] += 1
        m["total_amt"] += p.total
        if p.status == "paid":
            m["paid_amt"] += p.total
        else:
            m["sched_amt"] += p.total

    for ym in sorted(by_month):
        m = by_month[ym]
        ws_m.append([ym, m["count"], _to_excel_num(m["sched_amt"]),
                     _to_excel_num(m["paid_amt"]), _to_excel_num(m["total_amt"])])
    for row in ws_m.iter_rows(min_row=2):
        for idx in (2, 3, 4):
            row[idx].number_format = "#,##0"
    for col, wd in zip("ABCDE", (12, 12, 22, 22, 24)):
        ws_m.column_dimensions[col].width = wd
    ws_m.freeze_panes = "A2"

    try:
        wb.save(xlsx_path)
    except OSError as e:
        log.warning("Laporan XLSX gagal ditulis (file mungkin sedang dibuka): %s", e)
        xlsx_path = None
    return csv_path, xlsx_path
