"""Tes untuk perbaikan P0 & fitur v2.0 (max_per_day, retry email, HTML email, multi-sheet XLSX, Web API)."""
from __future__ import annotations

import base64
import json
import threading
import urllib.request
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from po_reminder.ledger import Ledger
from po_reminder.models import Payment, PurchaseOrder
from po_reminder.reminders import ConsoleNotifier, Notifier, format_html_message, run_reminders
from po_reminder.report import write_reports
from po_reminder.scheduler import schedule
from po_reminder.service import collect_files
from po_reminder.textutil import find_dates, format_idr, parse_idr
from po_reminder.web_api import create_server, dump_config_toml


# ----------------------------------------------------------------- P0-1: max_per_day > 1 end-to-end
def test_max_per_day_two_end_to_end_with_sqlite(tmp_path):
    with Ledger(tmp_path / "m.db") as led:
        days = {"meroke": 30}
        po1 = PurchaseOrder("PO-1", "meroke", Decimal("10000000"), date(2026, 11, 2), "a.xlsx")
        po2 = PurchaseOrder("PO-2", "meroke", Decimal("20000000"), date(2026, 11, 2), "b.xlsx")
        po3 = PurchaseOrder("PO-3", "meroke", Decimal("30000000"), date(2026, 11, 2), "c.xlsx")

        # Simpan 2 PO di hari yang sama (2026-12-02)
        for p in schedule([po1, po2], days, occupied=led.occupied_dates(), max_per_day=2):
            led.save(p)
        assert led.get("PO-1").pay_date == date(2026, 12, 2)
        assert led.get("PO-2").pay_date == date(2026, 12, 2)
        assert led.occupied_dates()[date(2026, 12, 2)] == 2

        # PO ke-3 harus digeser ke hari kerja berikutnya (2026-12-03)
        p3 = schedule([po3], days, occupied=led.occupied_dates(), max_per_day=2)[0]
        led.save(p3)
        assert p3.pay_date == date(2026, 12, 3)


# ----------------------------------------------------------------- P0-2: Console tidak boleh menutupi kegagalan Email
class _FailingEmail(Notifier):
    name = "email"

    def send(self, subject, body, html_body=None):
        raise RuntimeError("SMTP connection refused")


class _WorkingEmail(Notifier):
    name = "email"

    def __init__(self):
        self.sent = []

    def send(self, subject, body, html_body=None):
        self.sent.append((subject, body, html_body))


def test_console_success_does_not_suppress_email_retry(tmp_path):
    with Ledger(tmp_path / "r.db") as led:
        led.save(Payment("PO-1", "meroke", Decimal("50000000"), date(2026, 11, 6),
                         date(2026, 12, 6), date(2026, 12, 7)))
        # Run 1: Console sukses, Email gagal -> TIDAK boleh ditandai sent di ledger!
        run1 = run_reminders(led, [ConsoleNotifier(), _FailingEmail()], date(2026, 12, 7), [7, 3, 1, 0])
        assert run1.failed_channels == ("email",)
        assert led.sent_kinds("PO-1") == set()

        # Run 2: Email pulih -> harus terkirim dan sekarang tercatat!
        ok_email = _WorkingEmail()
        run2 = run_reminders(led, [ConsoleNotifier(), ok_email], date(2026, 12, 7), [7, 3, 1, 0])
        assert len(ok_email.sent) == 1
        assert ok_email.sent[0][2] and "<table" in ok_email.sent[0][2]  # HTML email terkirim
        assert "T-0" in led.sent_kinds("PO-1")
        assert run2.failed_channels == ()


# ----------------------------------------------------------------- P0-4: Parser angka desimal & tanggal numerik
def test_parse_idr_decimals_and_format():
    assert parse_idr("Rp 1.234.567,50") == Decimal("1234567.50")
    assert parse_idr("1,234,567.50") == Decimal("1234567.50")
    assert format_idr(Decimal("347040000")) == "Rp 347.040.000"
    assert format_idr(Decimal("1234567.50")) == "Rp 1.234.567,50"


def test_find_dates_numeric_formats():
    assert find_dates("diambil tgl 06/11/2026")[0][0] == date(2026, 11, 6)
    assert find_dates("diambil 02-11-2026")[0][0] == date(2026, 11, 2)


def test_collect_files_skips_ignored_dirs(tmp_path):
    root = tmp_path / "proj"
    arsip = root / "arsip"
    arsip.mkdir(parents=True)
    (root / "ok.xlsx").write_bytes(b"x")
    (arsip / "archived.xlsx").write_bytes(b"x")
    found = collect_files([root])
    assert [f.name for f in found] == ["ok.xlsx"]


# ----------------------------------------------------------------- P2: Multi-sheet Excel & SQLite Backup
def test_multisheet_xlsx_and_backup(tmp_path):
    pays = [
        Payment("PO-A", "meroke", Decimal("100000000.50"), date(2026, 11, 6), date(2026, 12, 6), date(2026, 12, 7)),
        Payment("PO-B", "kertopaten", Decimal("50000000"), date(2026, 10, 1), date(2026, 11, 15), date(2026, 11, 16),
                status="paid", paid_at="2026-11-16T09:00:00", payment_ref="TRF-01"),
    ]
    csv_p, xlsx_p = write_reports(pays, tmp_path / "rep", date(2026, 12, 8))
    assert csv_p.exists() and xlsx_p.exists()
    wb = openpyxl.load_workbook(xlsx_p)
    try:
        assert wb.sheetnames == ["Jadwal Pembayaran", "Ringkasan Vendor", "Cashflow Bulanan"]
        ws = wb["Jadwal Pembayaran"]
        assert ws["J3"].value == "overdue"       # PO-A jatuh 7 Des, today 8 Des -> overdue
        assert ws["I3"].value == 100000000.5     # desimal tidak terpotong!
        assert ws["L2"].value == "TRF-01"
    finally:
        wb.close()

    with Ledger(tmp_path / "src.db") as led:
        led.save(pays[0])
        bkp = led.backup(tmp_path / "backups" / "copy.db")
        assert bkp.exists()
    with Ledger(bkp) as led2:
        assert led2.get("PO-A").total == Decimal("100000000.50")


# ----------------------------------------------------------------- P1/P2: Web Workbench REST API End-to-End
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _req(base_url: str, path: str, payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method="POST" if data is not None else "GET",
    )
    with _NO_PROXY_OPENER.open(req, timeout=10) as r:
        return r.status, r.headers.get("Content-Type", ""), r.read()


def test_web_api_end_to_end(tmp_path):
    cfg_path = tmp_path / "config.toml"
    cfg = {
        "timezone": "Asia/Jakarta",
        "db_path": str(tmp_path / "data" / "app.db"),
        "report_dir": str(tmp_path / "reports"),
        "log_dir": str(tmp_path / "logs"),
        "attachment_dir": str(tmp_path / "attachments"),
        "inbox": {"dirs": [str(tmp_path / "inbox")], "max_age_days": 60, "ignore": ["pelunasan"]},
        "vendors": {
            "kertopaten": {"payment_days": 45, "keywords": ["kertopaten"]},
            "meroke": {"payment_days": 30, "keywords": ["meroke"]},
        },
        "schedule": {"holidays": ["2026-12-25"], "max_per_day": 2},
        "reminders": {"lead_days": [7, 3, 1, 0]},
        "notifiers": {"console": {"enabled": True}},
    }
    cfg_path.write_text(dump_config_toml(cfg), encoding="utf-8")

    server, ctx = create_server(cfg_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Serve index.html
        st, ctype, raw = _req(base, "/")
        assert st == 200 and "text/html" in ctype and b"PO Reminder Workbench" in raw

        # 2. Manual PO with slash in PO ID
        st, _, raw = _req(base, "/api/payments/manual", {
            "vendor": "kertopaten", "po_id": "46/TM/X/2026",
            "pickup_date": "2026-11-02", "total": "205675000",
        })
        assert st == 201
        created = json.loads(raw)["payment"]
        assert created["pay_date"] == "2026-12-17"

        # 3. Dashboard summary
        st, _, raw = _req(base, "/api/dashboard")
        dash = json.loads(raw)
        assert dash["kpi"]["total_orders"] == 1
        assert len(dash["cashflow_30d"]) == 30

        # 4. Reschedule manual
        st, _, raw = _req(base, "/api/payments/reschedule", {
            "po_id": "46/TM/X/2026", "pay_date": "2026-12-18", "reason": "Geser 1 hari",
        })
        assert st == 200 and json.loads(raw)["payment"]["pay_date"] == "2026-12-18"

        # 5. Mark paid with proof attachment
        proof_b64 = base64.b64encode(b"FAKE-PDF-PROOF").decode("ascii")
        st, _, raw = _req(base, "/api/payments/mark-paid", {
            "po_id": "46/TM/X/2026", "payment_ref": "BCA-9988", "payment_method": "Transfer BCA",
            "proof_file_name": "bukti.pdf", "proof_file_b64": proof_b64,
        })
        res_paid = json.loads(raw)
        assert st == 200 and res_paid["payment"]["status"] == "paid"
        att_id = res_paid["attachment"]["id"]

        # 6. Download attachment
        st, _, raw = _req(base, f"/api/attachments/{att_id}")
        assert st == 200 and raw == b"FAKE-PDF-PROOF"

        # 7. Detail endpoint with slash in PO ID
        st, _, raw = _req(base, "/api/payments/detail?po_id=46%2FTM%2FX%2F2026")
        detail = json.loads(raw)
        assert detail["payment"]["payment_ref"] == "BCA-9988"
        assert len(detail["attachments"]) == 1

        # 8. HITL review queue resolve
        rid = ctx.ledger.add_review_item("bad.pdf", "inbox/bad.pdf", "raw text", "Total tidak cocok")
        st, _, raw = _req(base, "/api/review?status=pending")
        assert len(json.loads(raw)["items"]) == 1
        st, _, raw = _req(base, "/api/review/resolve", {
            "id": rid, "action": "approve", "vendor": "meroke",
            "po_id": "MEROKE-20261110", "pickup_date": "2026-11-10", "total": "90000000",
        })
        assert st == 200 and json.loads(raw)["payment"]["po_id"] == "MEROKE-20261110"

        # 9. Download Excel report
        st, ctype, raw = _req(base, "/api/reports/download?format=xlsx")
        assert st == 200 and raw[:2] == b"PK"  # ZIP/XLSX magic bytes

        # 10. Backup & Audit logs
        st, _, raw = _req(base, "/api/backup", {})
        assert st == 200 and json.loads(raw)["ok"] is True
        st, _, raw = _req(base, "/api/audit")
        assert st == 200 and len(json.loads(raw)["logs"]) >= 4
    finally:
        server.shutdown()
        server.server_close()
        ctx.close()
