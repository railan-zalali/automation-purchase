"""Penyimpanan status (SQLite): jadwal bayar, riwayat pengingat per kanal, HITL review, lampiran & audit log."""
from __future__ import annotations

import json
import logging
import sqlite3
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .models import Attachment, AuditEntry, Payment, ReviewItem

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS payments(
  po_id TEXT PRIMARY KEY,
  vendor TEXT NOT NULL,
  source_file TEXT,
  total TEXT NOT NULL,
  pickup_date TEXT NOT NULL,
  raw_due TEXT NOT NULL,
  pay_date TEXT NOT NULL,
  adjustments TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'scheduled',
  paid_at TEXT,
  payment_ref TEXT,
  payment_method TEXT,
  notes TEXT,
  warnings TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders(
  po_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  sent_at TEXT NOT NULL,
  channels TEXT,
  PRIMARY KEY(po_id, kind)
);

CREATE TABLE IF NOT EXISTS reminder_deliveries(
  po_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  channel TEXT NOT NULL,
  status TEXT NOT NULL,
  error_message TEXT,
  sent_at TEXT NOT NULL,
  PRIMARY KEY(po_id, kind, channel)
);

CREATE TABLE IF NOT EXISTS review_queue(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  file_name TEXT NOT NULL,
  source_path TEXT NOT NULL DEFAULT '',
  raw_text TEXT NOT NULL DEFAULT '',
  error_message TEXT NOT NULL DEFAULT '',
  extracted_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  po_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  file_name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_id TEXT NOT NULL,
  action TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT 'system',
  payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _row_to_payment(r) -> Payment:
    keys = r.keys()
    return Payment(
        po_id=r["po_id"],
        vendor=r["vendor"],
        total=Decimal(r["total"]),
        pickup_date=date.fromisoformat(r["pickup_date"]),
        raw_due=date.fromisoformat(r["raw_due"]),
        pay_date=date.fromisoformat(r["pay_date"]),
        adjustments=json.loads(r["adjustments"]),
        source_file=r["source_file"] or "",
        status=r["status"],
        paid_at=r["paid_at"],
        payment_ref=r["payment_ref"] if "payment_ref" in keys else None,
        payment_method=r["payment_method"] if "payment_method" in keys else None,
        notes=r["notes"] if "notes" in keys else None,
        warnings=json.loads(r["warnings"]) if "warnings" in keys and r["warnings"] else [],
    )


class Ledger:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError as e:  # mis. DB di network share
            log.warning("WAL tidak aktif: %s", e)
        self.db.executescript(SCHEMA)
        self._migrate()

    def close(self) -> None:
        if getattr(self, "db", None) is not None:
            self.db.close()

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def backup(self, dest: str | Path) -> Path:
        """Backup atomik menggunakan SQLite Online Backup API."""
        dest_p = Path(dest)
        dest_p.parent.mkdir(parents=True, exist_ok=True)
        dst = sqlite3.connect(str(dest_p))
        try:
            with dst:
                self.db.backup(dst)
        finally:
            dst.close()
        return dest_p

    def _migrate(self) -> None:
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(payments)")}
        additions = [
            ("paid_at", "TEXT"),
            ("payment_ref", "TEXT"),
            ("payment_method", "TEXT"),
            ("notes", "TEXT"),
            ("warnings", "TEXT NOT NULL DEFAULT '[]'"),
        ]
        with self.db:
            for col, typ in additions:
                if col not in cols:
                    self.db.execute(f"ALTER TABLE payments ADD COLUMN {col} {typ}")
            # Hapus UNIQUE index lama agar max_per_day > 1 bekerja end-to-end
            self.db.execute("DROP INDEX IF EXISTS idx_payments_pay_date")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_payments_pay_date_lookup ON payments(pay_date)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_payments_status ON payments(status)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_id)")

    # ------------------------------------------------------------------ payments
    def get(self, po_id: str) -> Payment | None:
        r = self.db.execute("SELECT * FROM payments WHERE po_id=?", (po_id,)).fetchone()
        return _row_to_payment(r) if r else None

    def all(self, status: str | None = None) -> list[Payment]:
        q, a = "SELECT * FROM payments", ()
        if status:
            q, a = q + " WHERE status=?", (status,)
        rows = self.db.execute(q + " ORDER BY pay_date, po_id", a).fetchall()
        return [_row_to_payment(r) for r in rows]

    def occupied_dates(self, exclude_po: set[str] = frozenset(),
                       include_paid: bool = False) -> Counter[date]:
        """Hitung jumlah PO per tanggal bayar agar scheduler menghormati max_per_day."""
        counts: Counter[date] = Counter()
        for p in self.all():
            if p.po_id in exclude_po:
                continue
            if not include_paid and p.status != "scheduled":
                continue
            counts[p.pay_date] += 1
        return counts

    def save(self, p: Payment, actor: str = "system") -> None:
        now = _now_iso()
        with self.db:
            self.db.execute(
                "INSERT INTO payments(po_id,vendor,source_file,total,pickup_date,raw_due,pay_date,"
                "adjustments,status,paid_at,payment_ref,payment_method,notes,warnings,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(po_id) DO UPDATE SET vendor=excluded.vendor, "
                "source_file=excluded.source_file, total=excluded.total, "
                "pickup_date=excluded.pickup_date, raw_due=excluded.raw_due, "
                "pay_date=excluded.pay_date, adjustments=excluded.adjustments, "
                "status=excluded.status, paid_at=excluded.paid_at, "
                "payment_ref=excluded.payment_ref, payment_method=excluded.payment_method, "
                "notes=excluded.notes, warnings=excluded.warnings, updated_at=excluded.updated_at",
                (p.po_id, p.vendor, p.source_file, str(p.total), p.pickup_date.isoformat(),
                 p.raw_due.isoformat(), p.pay_date.isoformat(),
                 json.dumps(p.adjustments, ensure_ascii=False),
                 p.status, p.paid_at, p.payment_ref, p.payment_method, p.notes,
                 json.dumps(p.warnings, ensure_ascii=False), now, now))

    def replace_payment_atomic(self, p: Payment, actor: str = "system") -> None:
        """Update PO yang berubah beserta reset riwayat pengingat secara atomik dalam 1 transaksi."""
        now = _now_iso()
        with self.db:
            self.db.execute("DELETE FROM reminders WHERE po_id=?", (p.po_id,))
            self.db.execute("DELETE FROM reminder_deliveries WHERE po_id=?", (p.po_id,))
            self.db.execute(
                "INSERT INTO payments(po_id,vendor,source_file,total,pickup_date,raw_due,pay_date,"
                "adjustments,status,paid_at,payment_ref,payment_method,notes,warnings,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(po_id) DO UPDATE SET vendor=excluded.vendor, "
                "source_file=excluded.source_file, total=excluded.total, "
                "pickup_date=excluded.pickup_date, raw_due=excluded.raw_due, "
                "pay_date=excluded.pay_date, adjustments=excluded.adjustments, "
                "status=excluded.status, paid_at=excluded.paid_at, "
                "payment_ref=excluded.payment_ref, payment_method=excluded.payment_method, "
                "notes=excluded.notes, warnings=excluded.warnings, updated_at=excluded.updated_at",
                (p.po_id, p.vendor, p.source_file, str(p.total), p.pickup_date.isoformat(),
                 p.raw_due.isoformat(), p.pay_date.isoformat(),
                 json.dumps(p.adjustments, ensure_ascii=False),
                 p.status, p.paid_at, p.payment_ref, p.payment_method, p.notes,
                 json.dumps(p.warnings, ensure_ascii=False), now, now))
            self._insert_audit(p.po_id, "rescheduled", actor, {
                "pay_date": p.pay_date.isoformat(), "total": str(p.total),
                "pickup_date": p.pickup_date.isoformat(),
            })

    def reschedule(self, po_id: str, new_pay_date: date, reason: str, actor: str = "user") -> Payment | None:
        ex = self.get(po_id)
        if not ex:
            return None
        old_date = ex.pay_date
        note = f"Manual reschedule ({old_date.isoformat()} -> {new_pay_date.isoformat()}): {reason or 'disesuaikan user'}"
        ex.pay_date = new_pay_date
        ex.adjustments = [*ex.adjustments, note]
        now = _now_iso()
        with self.db:
            self.db.execute(
                "UPDATE payments SET pay_date=?, adjustments=?, updated_at=? WHERE po_id=?",
                (new_pay_date.isoformat(), json.dumps(ex.adjustments, ensure_ascii=False), now, po_id))
            self.db.execute("DELETE FROM reminders WHERE po_id=?", (po_id,))
            self.db.execute("DELETE FROM reminder_deliveries WHERE po_id=?", (po_id,))
            self._insert_audit(po_id, "manual_reschedule", actor, {
                "from": old_date.isoformat(), "to": new_pay_date.isoformat(), "reason": reason,
            })
        return ex

    def delete(self, po_id: str, actor: str = "system") -> None:
        with self.db:
            self.db.execute("DELETE FROM payments WHERE po_id=?", (po_id,))
            self.db.execute("DELETE FROM reminders WHERE po_id=?", (po_id,))
            self.db.execute("DELETE FROM reminder_deliveries WHERE po_id=?", (po_id,))
            self._insert_audit(po_id, "deleted", actor, {})

    def mark_paid(self, po_id: str, paid_at: str | None = None,
                  payment_ref: str | None = None, payment_method: str | None = None,
                  notes: str | None = None, actor: str = "user") -> bool:
        now = _now_iso()
        paid_ts = paid_at or now
        with self.db:
            c = self.db.execute(
                "UPDATE payments SET status='paid', paid_at=?, payment_ref=COALESCE(?, payment_ref), "
                "payment_method=COALESCE(?, payment_method), notes=COALESCE(?, notes), updated_at=? "
                "WHERE po_id=?",
                (paid_ts, payment_ref, payment_method, notes, now, po_id))
            if c.rowcount > 0:
                self._insert_audit(po_id, "mark_paid", actor, {
                    "paid_at": paid_ts, "payment_ref": payment_ref, "payment_method": payment_method,
                })
        return c.rowcount > 0

    def mark_unpaid(self, po_id: str, actor: str = "user") -> bool:
        """Batalkan status lunas dan reset riwayat pengingat agar bisa dikirim lagi."""
        with self.db:
            c = self.db.execute(
                "UPDATE payments SET status='scheduled', paid_at=NULL, updated_at=? WHERE po_id=?",
                (_now_iso(), po_id))
            self.db.execute("DELETE FROM reminders WHERE po_id=?", (po_id,))
            self.db.execute("DELETE FROM reminder_deliveries WHERE po_id=?", (po_id,))
            if c.rowcount > 0:
                self._insert_audit(po_id, "mark_unpaid", actor, {})
        return c.rowcount > 0

    def reset_scheduled(self, actor: str = "system") -> int:
        """Hapus semua jadwal yang belum lunas (dipakai setelah config berubah)."""
        ids = [r["po_id"] for r in self.db.execute("SELECT po_id FROM payments WHERE status<>'paid'")]
        with self.db:
            self.db.executemany("DELETE FROM reminders WHERE po_id=?", [(i,) for i in ids])
            self.db.executemany("DELETE FROM reminder_deliveries WHERE po_id=?", [(i,) for i in ids])
            c = self.db.execute("DELETE FROM payments WHERE status<>'paid'")
            self._insert_audit("*", "reset_scheduled", actor, {"deleted_count": c.rowcount})
        return c.rowcount

    # ------------------------------------------------------------------ reminders
    def sent_kinds(self, po_id: str) -> set[str]:
        return {r["kind"] for r in self.db.execute("SELECT kind FROM reminders WHERE po_id=?", (po_id,))}

    def record_sent(self, po_id: str, kind: str, channels: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO reminders VALUES(?,?,?,?)",
                            (po_id, kind, _now_iso(), channels))

    def sent_channels(self, po_id: str, kind: str) -> set[str]:
        rows = self.db.execute(
            "SELECT channel FROM reminder_deliveries WHERE po_id=? AND kind=? AND status IN ('sent','superseded')",
            (po_id, kind)).fetchall()
        return {r["channel"] for r in rows}

    def record_delivery(self, po_id: str, kind: str, channel: str, status: str,
                        error_message: str | None = None) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO reminder_deliveries(po_id,kind,channel,status,error_message,sent_at) "
                "VALUES(?,?,?,?,?,?)",
                (po_id, kind, channel, status, error_message, _now_iso()))

    def reminder_history(self, po_id: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT kind, channel, status, error_message, sent_at FROM reminder_deliveries "
            "WHERE po_id=? ORDER BY sent_at DESC", (po_id,)).fetchall()
        if rows:
            return [dict(r) for r in rows]
        legacy = self.db.execute(
            "SELECT kind, channels, sent_at FROM reminders WHERE po_id=? ORDER BY sent_at DESC",
            (po_id,)).fetchall()
        return [{"kind": r["kind"], "channel": r["channels"], "status": "sent",
                 "error_message": None, "sent_at": r["sent_at"]} for r in legacy]

    # ------------------------------------------------------------------ review queue (HITL)
    def add_review_item(self, file_name: str, source_path: str, raw_text: str,
                        error_message: str, extracted: dict | None = None) -> int:
        # Hindari duplikat pending untuk file & error yang sama
        ex = self.db.execute(
            "SELECT id FROM review_queue WHERE file_name=? AND status='pending'",
            (file_name,)).fetchone()
        now = _now_iso()
        payload = json.dumps(extracted or {}, ensure_ascii=False)
        with self.db:
            if ex:
                self.db.execute(
                    "UPDATE review_queue SET source_path=?, raw_text=?, error_message=?, "
                    "extracted_json=?, created_at=? WHERE id=?",
                    (source_path, raw_text, error_message, payload, now, ex["id"]))
                return int(ex["id"])
            c = self.db.execute(
                "INSERT INTO review_queue(file_name,source_path,raw_text,error_message,extracted_json,status,created_at) "
                "VALUES(?,?,?,?,?,'pending',?)",
                (file_name, source_path, raw_text, error_message, payload, now))
            return int(c.lastrowid)

    def list_review_items(self, status: str | None = "pending") -> list[ReviewItem]:
        q, a = "SELECT * FROM review_queue", ()
        if status:
            q, a = q + " WHERE status=?", (status,)
        rows = self.db.execute(q + " ORDER BY created_at DESC", a).fetchall()
        return [
            ReviewItem(
                id=r["id"], file_name=r["file_name"], source_path=r["source_path"],
                raw_text=r["raw_text"], error_message=r["error_message"],
                extracted=json.loads(r["extracted_json"] or "{}"),
                status=r["status"], created_at=r["created_at"], resolved_at=r["resolved_at"],
            )
            for r in rows
        ]

    def resolve_review_item(self, item_id: int, status: str = "resolved") -> bool:
        with self.db:
            c = self.db.execute(
                "UPDATE review_queue SET status=?, resolved_at=? WHERE id=?",
                (status, _now_iso(), item_id))
        return c.rowcount > 0

    # ------------------------------------------------------------------ attachments
    def add_attachment(self, po_id: str, kind: str, file_name: str, file_path: str) -> Attachment:
        now = _now_iso()
        with self.db:
            c = self.db.execute(
                "INSERT INTO attachments(po_id,kind,file_name,file_path,uploaded_at) VALUES(?,?,?,?,?)",
                (po_id, kind, file_name, file_path, now))
            aid = int(c.lastrowid)
        return Attachment(aid, po_id, kind, file_name, file_path, now)

    def list_attachments(self, po_id: str) -> list[Attachment]:
        rows = self.db.execute(
            "SELECT * FROM attachments WHERE po_id=? ORDER BY uploaded_at DESC", (po_id,)).fetchall()
        return [Attachment(r["id"], r["po_id"], r["kind"], r["file_name"], r["file_path"], r["uploaded_at"])
                for r in rows]

    def get_attachment(self, attachment_id: int) -> Attachment | None:
        r = self.db.execute("SELECT * FROM attachments WHERE id=?", (attachment_id,)).fetchone()
        return Attachment(r["id"], r["po_id"], r["kind"], r["file_name"], r["file_path"], r["uploaded_at"]) if r else None

    # ------------------------------------------------------------------ audit logs
    def _insert_audit(self, entity_id: str, action: str, actor: str, payload: dict) -> None:
        self.db.execute(
            "INSERT INTO audit_logs(entity_id,action,actor,payload,created_at) VALUES(?,?,?,?,?)",
            (entity_id, action, actor, json.dumps(payload, ensure_ascii=False), _now_iso()))

    def log_audit(self, entity_id: str, action: str, actor: str = "system", payload: dict | None = None) -> None:
        with self.db:
            self._insert_audit(entity_id, action, actor, payload or {})

    def list_audit_logs(self, limit: int = 100, entity_id: str | None = None) -> list[AuditEntry]:
        if entity_id:
            rows = self.db.execute(
                "SELECT * FROM audit_logs WHERE entity_id=? ORDER BY id DESC LIMIT ?",
                (entity_id, limit)).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            AuditEntry(r["id"], r["entity_id"], r["action"], r["actor"],
                       json.loads(r["payload"] or "{}"), r["created_at"])
            for r in rows
        ]
