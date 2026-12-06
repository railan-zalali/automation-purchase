import os
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from po_reminder.cli import load_dotenv
from po_reminder.ledger import Ledger
from po_reminder.models import Payment
from po_reminder.report import HEADERS, _rows
from po_reminder.service import archive_files


def pay(po_id="A", pay_date=date(2026, 12, 7), status="scheduled"):
    return Payment(po_id, "meroke", Decimal(1_000_000), date(2026, 11, 6),
                   date(2026, 12, 6), pay_date, status=status)


def test_mark_paid_sets_paid_at_and_mark_unpaid_resets(tmp_path):
    led = Ledger(tmp_path / "l.db")
    led.save(pay())
    assert led.mark_paid("A")
    p = led.get("A")
    assert p.status == "paid" and p.paid_at
    led.record_sent("A", "T-0", "console")
    assert led.sent_kinds("A") == {"T-0"}
    assert led.mark_unpaid("A")
    p = led.get("A")
    assert p.status == "scheduled" and p.paid_at is None and led.sent_kinds("A") == set()


def test_multiple_payments_same_day_supported_in_ledger(tmp_path):
    led = Ledger(tmp_path / "l.db")
    led.save(pay("A"))
    led.save(pay("B"))
    occ = led.occupied_dates()
    assert occ[date(2026, 12, 7)] == 2
    led.close()


def test_reset_scheduled_keeps_paid(tmp_path):
    led = Ledger(tmp_path / "l.db")
    led.save(pay("A"))
    led.save(pay("B", pay_date=date(2026, 12, 8)))
    led.mark_paid("B")
    assert led.reset_scheduled() == 1
    assert led.get("A") is None and led.get("B").status == "paid"


def test_archive_files_renames_collisions(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    first = src / "a.pdf"
    first.write_text("x")
    moved = archive_files([first], tmp_path / "arsip")
    assert moved[0].name == "a.pdf" and not first.exists()

    second = src / "a.pdf"
    second.write_text("y")
    moved = archive_files([second], tmp_path / "arsip")
    assert moved[0].name == "a_1.pdf" and moved[0].read_text() == "y"


def test_load_dotenv(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text("# komentar\nFOO=bar\nBAZ='qux'\n")
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.delenv("BAZ", raising=False)
    load_dotenv(str(p))
    assert os.environ["FOO"] == "bar" and os.environ["BAZ"] == "qux"


def test_report_includes_paid_date():
    p = pay(status="paid")
    p.paid_at = "2026-12-07T08:00:00"
    row = list(_rows([p]))[0]
    assert row[HEADERS.index("Tgl Lunas")] == "2026-12-07"


def test_write_reports_survives_locked_xlsx(tmp_path, monkeypatch):
    import openpyxl

    from po_reminder.report import write_reports

    def boom(self, path):
        raise PermissionError("file sedang dibuka di Excel")

    monkeypatch.setattr(openpyxl.Workbook, "save", boom)
    csv_p, xlsx_p = write_reports([pay()], tmp_path, date(2026, 12, 7))
    assert csv_p is not None and csv_p.exists()
    assert xlsx_p is None
