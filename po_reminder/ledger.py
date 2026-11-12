"""Penyimpanan status (SQLite): jadwal bayar + riwayat pengingat terkirim. Idempoten."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .models import Payment

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS payments(
  po_id TEXT PRIMARY KEY, vendor TEXT NOT NULL, source_file TEXT, total TEXT NOT NULL,
  pickup_date TEXT NOT NULL, raw_due TEXT NOT NULL, pay_date TEXT NOT NULL,
  adjustments TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'scheduled',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reminders(
  po_id TEXT NOT NULL, kind TEXT NOT NULL, sent_at TEXT NOT NULL, channels TEXT,
  PRIMARY KEY(po_id, kind));
"""


def _row_to_payment(r) -> Payment:
    return Payment(r["po_id"], r["vendor"], Decimal(r["total"]), date.fromisoformat(r["pickup_date"]),
                   date.fromisoformat(r["raw_due"]), date.fromisoformat(r["pay_date"]),
                   json.loads(r["adjustments"]), r["source_file"] or "", r["status"],
                   r["paid_at"])


class Ledger:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=10)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError as e:  # mis. DB di network share
            log.warning("WAL tidak aktif: %s", e)
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(payments)")}
        if "paid_at" not in cols:
            with self.db:
                self.db.execute("ALTER TABLE payments ADD COLUMN paid_at TEXT")
        try:
            with self.db:
                self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_pay_date "
                                "ON payments(pay_date)")
        except sqlite3.IntegrityError as e:
            log.warning("Indeks unik pay_date tidak dibuat (ada tanggal ganda): %s", e)

    def get(self, po_id: str) -> Payment | None:
        r = self.db.execute("SELECT * FROM payments WHERE po_id=?", (po_id,)).fetchone()
        return _row_to_payment(r) if r else None

    def all(self, status: str | None = None) -> list[Payment]:
        q, a = "SELECT * FROM payments", ()
        if status:
            q, a = q + " WHERE status=?", (status,)
        rows = self.db.execute(q + " ORDER BY pay_date, po_id", a).fetchall()
        return [_row_to_payment(r) for r in rows]

    def occupied_dates(self, exclude_po: set[str] = frozenset()) -> set[date]:
        return {p.pay_date for p in self.all() if p.po_id not in exclude_po}

    def save(self, p: Payment) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self.db:
            self.db.execute(
                "INSERT INTO payments(po_id,vendor,source_file,total,pickup_date,raw_due,pay_date,"
                "adjustments,status,paid_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(po_id) DO UPDATE SET vendor=excluded.vendor, "
                "source_file=excluded.source_file, total=excluded.total, "
                "pickup_date=excluded.pickup_date, raw_due=excluded.raw_due, "
                "pay_date=excluded.pay_date, adjustments=excluded.adjustments, "
                "status=excluded.status, paid_at=excluded.paid_at, updated_at=excluded.updated_at",
                (p.po_id, p.vendor, p.source_file, str(p.total), p.pickup_date.isoformat(),
                 p.raw_due.isoformat(), p.pay_date.isoformat(), json.dumps(p.adjustments, ensure_ascii=False),
                 p.status, p.paid_at, now, now))

    def delete(self, po_id: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM payments WHERE po_id=?", (po_id,))
            self.db.execute("DELETE FROM reminders WHERE po_id=?", (po_id,))

    def mark_paid(self, po_id: str) -> bool:
        now = datetime.now().isoformat(timespec="seconds")
        with self.db:
            c = self.db.execute("UPDATE payments SET status='paid', paid_at=?, updated_at=? WHERE po_id=?",
                                (now, now, po_id))
        return c.rowcount > 0

    def mark_unpaid(self, po_id: str) -> bool:
        """Batalkan status lunas dan reset riwayat pengingat agar bisa dikirim lagi."""
        with self.db:
            c = self.db.execute("UPDATE payments SET status='scheduled', paid_at=NULL, updated_at=? "
                                "WHERE po_id=?",
                                (datetime.now().isoformat(timespec="seconds"), po_id))
            self.db.execute("DELETE FROM reminders WHERE po_id=?", (po_id,))
        return c.rowcount > 0

    def reset_scheduled(self) -> int:
        """Hapus semua jadwal yang belum lunas (dipakai setelah config berubah)."""
        ids = [r["po_id"] for r in self.db.execute("SELECT po_id FROM payments WHERE status<>'paid'")]
        with self.db:
            self.db.executemany("DELETE FROM reminders WHERE po_id=?", [(i,) for i in ids])
            c = self.db.execute("DELETE FROM payments WHERE status<>'paid'")
        return c.rowcount

    def sent_kinds(self, po_id: str) -> set[str]:
        return {r["kind"] for r in self.db.execute("SELECT kind FROM reminders WHERE po_id=?", (po_id,))}

    def record_sent(self, po_id: str, kind: str, channels: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO reminders VALUES(?,?,?,?)",
                            (po_id, kind, datetime.now().isoformat(timespec="seconds"), channels))
