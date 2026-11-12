"""Pelaporan jadwal pembayaran: tabel konsol, CSV, dan XLSX."""
from __future__ import annotations

import csv
import logging
from datetime import date
from pathlib import Path

from .models import Payment
from .textutil import DAY_NAMES_ID

log = logging.getLogger(__name__)

HEADERS = ["No", "Vendor", "No. PO", "File", "Tgl Ambil", "Tenggat Awal", "Tgl Bayar", "Hari",
           "Total (Rp)", "Status", "Tgl Lunas", "Penyesuaian"]


def _rows(pays: list[Payment]):
    for i, p in enumerate(sorted(pays, key=lambda x: (x.pay_date, x.po_id)), 1):
        yield [i, p.vendor.title(), p.po_id, p.source_file, p.pickup_date, p.raw_due, p.pay_date,
               DAY_NAMES_ID[p.pay_date.weekday()], p.total, p.status,
               p.paid_at[:10] if p.paid_at else "-", " | ".join(p.adjustments) or "-"]


def console_table(pays: list[Payment]) -> str:
    lines = [f"{'Vendor':<11}{'No. PO':<16}{'Ambil':<12}{'Tenggat':<12}{'BAYAR':<12}{'Hari':<8}{'Status':<10}{'Total (Rp)':>16}  Catatan"]
    for p in sorted(pays, key=lambda x: (x.pay_date, x.po_id)):
        lines.append(f"{p.vendor.title():<11}{p.po_id:<16}{p.pickup_date.isoformat():<12}{p.raw_due.isoformat():<12}"
                     f"{p.pay_date.isoformat():<12}{DAY_NAMES_ID[p.pay_date.weekday()]:<8}{p.status:<10}{p.total:>16,.0f}  "
                     f"{'; '.join(p.adjustments)}")
    return "\n".join(lines)


def write_reports(pays: list[Payment], outdir: str | Path,
                  today: date) -> tuple[Path | None, Path | None]:
    """Tulis CSV + XLSX. File yang sedang dibuka di Excel tidak boleh menggagalkan run."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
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
    ws = wb.active
    ws.title = "Jadwal Pembayaran"
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E78")
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            if isinstance(c.value, date):
                c.number_format = "yyyy-mm-dd"
        row[8].number_format = "#,##0"
        row[8].value = int(row[8].value)
    n = len(rows)
    ws.append([])
    ws.append(["", "", "", "", "", "", "", "TOTAL", f"=SUM(I2:I{n + 1})" if n else 0])
    ws.cell(ws.max_row, 9).number_format = "#,##0"
    ws.cell(ws.max_row, 8).font = ws.cell(ws.max_row, 9).font = Font(bold=True)
    for col, wd in zip("ABCDEFGHIJKL", (5, 12, 18, 34, 12, 13, 12, 9, 18, 11, 12, 70)):
        ws.column_dimensions[col].width = wd
    ws.freeze_panes = "A2"
    try:
        wb.save(xlsx_path)
    except OSError as e:
        log.warning("Laporan XLSX gagal ditulis (file mungkin sedang dibuka): %s", e)
        xlsx_path = None
    return csv_path, xlsx_path
