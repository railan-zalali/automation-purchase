"""Penyimpanan status (SQLite): jadwal bayar, riwayat pengingat per kanal, HITL review, lampiran & audit log."""
from __future__ import annotations

import json
import logging
import os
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

CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vendor TEXT NOT NULL,
  catalog_name TEXT NOT NULL,
  po_display_name TEXT NOT NULL,
  packaging TEXT NOT NULL DEFAULT '',
  unit_mode TEXT NOT NULL DEFAULT 'ton',
  kg_per_dus REAL NOT NULL DEFAULT 0,
  price_per_kg TEXT NOT NULL,
  warehouse TEXT NOT NULL DEFAULT 'ALL',
  stock_info TEXT NOT NULL DEFAULT '-',
  aliases_json TEXT NOT NULL DEFAULT '[]',
  price_date TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS po_documents(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  po_id TEXT NOT NULL,
  vendor TEXT NOT NULL,
  seq_number INTEGER,
  po_date TEXT NOT NULL,
  pickup_date TEXT NOT NULL,
  driver_name TEXT NOT NULL DEFAULT '',
  vehicle_no TEXT NOT NULL DEFAULT '',
  warehouse TEXT NOT NULL DEFAULT '',
  transport_mode TEXT NOT NULL DEFAULT 'SENDIRI',
  total_weight_kg TEXT NOT NULL DEFAULT '0',
  grand_total TEXT NOT NULL DEFAULT '0',
  generated_file_name TEXT NOT NULL DEFAULT '',
  generated_file_path TEXT NOT NULL DEFAULT '',
  source_photo_path TEXT NOT NULL DEFAULT '',
  ocr_engine TEXT NOT NULL DEFAULT '',
  ocr_raw_text TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS po_line_items(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  po_doc_id INTEGER NOT NULL,
  line_no INTEGER NOT NULL,
  product_id INTEGER,
  display_name TEXT NOT NULL,
  packaging_label TEXT NOT NULL DEFAULT '',
  qty_input TEXT NOT NULL,
  unit_input TEXT NOT NULL,
  kg_per_dus REAL NOT NULL DEFAULT 0,
  total_kg TEXT NOT NULL,
  unit_price TEXT NOT NULL,
  subtotal TEXT NOT NULL,
  match_confidence REAL NOT NULL DEFAULT 1.0,
  raw_ocr_line TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS po_sequences(
  vendor TEXT NOT NULL,
  year INTEGER NOT NULL,
  last_seq INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(vendor, year)
);

CREATE TABLE IF NOT EXISTS settlement_documents(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  po_id TEXT NOT NULL UNIQUE,
  vendor TEXT NOT NULL DEFAULT 'kertopaten',
  seq_number INTEGER NOT NULL,
  settlement_no TEXT NOT NULL,
  settlement_date TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'regular',
  po_total TEXT NOT NULL,
  fees_json TEXT NOT NULL DEFAULT '[]',
  fee_total TEXT NOT NULL DEFAULT '0',
  net_transfer TEXT NOT NULL,
  file_name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  items_source TEXT NOT NULL DEFAULT '',
  trigger_source TEXT NOT NULL DEFAULT 'auto_h3',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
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
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_products_vendor ON products(vendor, active)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_po_docs_po_id ON po_documents(po_id)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_po_items_doc ON po_line_items(po_doc_id)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_settlement_po_id ON settlement_documents(po_id)")
            # Sinkronisasi aturan: produk Kertopaten kemasan 1 Kg default ke satuan Dus (20 Kg/dus)
            self.db.execute(
                "UPDATE products SET unit_mode='dus', kg_per_dus=CASE WHEN kg_per_dus<=0 THEN 20 ELSE kg_per_dus END "
                "WHERE vendor='kertopaten' AND (packaging='@ 1 Kg' OR catalog_name LIKE '%-1')"
            )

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

    # ------------------------------------------------------------------ product catalog
    @staticmethod
    def _row_to_product(r) -> dict:
        return {
            "id": int(r["id"]),
            "vendor": r["vendor"],
            "catalog_name": r["catalog_name"],
            "po_display_name": r["po_display_name"],
            "packaging": r["packaging"] or "",
            "unit_mode": r["unit_mode"] or "ton",
            "kg_per_dus": float(r["kg_per_dus"] or 0),
            "price_per_kg": str(r["price_per_kg"]),
            "price_num": float(Decimal(str(r["price_per_kg"]))),
            "warehouse": r["warehouse"] or "ALL",
            "stock_info": r["stock_info"] or "-",
            "aliases": json.loads(r["aliases_json"] or "[]"),
            "price_date": r["price_date"] or "",
            "active": bool(r["active"]),
            "updated_at": r["updated_at"],
        }

    def count_products(self) -> int:
        r = self.db.execute("SELECT COUNT(*) AS n FROM products").fetchone()
        return int(r["n"])

    def list_products(self, vendor: str | None = None, active_only: bool = True, q: str = "") -> list[dict]:
        clauses, args = [], []
        if vendor and vendor != "all":
            clauses.append("vendor=?")
            args.append(vendor.lower())
        if active_only:
            clauses.append("active=1")
        sql = "SELECT * FROM products"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY vendor, id"
        rows = [self._row_to_product(r) for r in self.db.execute(sql, args).fetchall()]
        q = (q or "").strip().lower()
        if q:
            rows = [
                p for p in rows
                if q in p["catalog_name"].lower()
                or q in p["po_display_name"].lower()
                or q in p["packaging"].lower()
                or any(q in a.lower() for a in p["aliases"])
            ]
        return rows

    def get_product(self, product_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        return self._row_to_product(r) if r else None

    def upsert_product(self, data: dict) -> dict:
        now = _now_iso()
        aliases = data.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(",") if a.strip()]
        aliases_json = json.dumps(aliases, ensure_ascii=False)
        price_str = str(Decimal(str(data["price_per_kg"])))
        vals = (
            str(data["vendor"]).strip().lower(),
            str(data["catalog_name"]).strip(),
            str(data.get("po_display_name") or data["catalog_name"]).strip(),
            str(data.get("packaging") or "").strip(),
            str(data.get("unit_mode") or "ton").strip().lower(),
            float(data.get("kg_per_dus") or 0),
            price_str,
            str(data.get("warehouse") or "ALL").strip().upper(),
            str(data.get("stock_info") or "-").strip(),
            aliases_json,
            str(data.get("price_date") or "").strip(),
            1 if data.get("active", True) else 0,
            now,
        )
        pid = data.get("id")
        with self.db:
            if pid:
                self.db.execute(
                    "UPDATE products SET vendor=?, catalog_name=?, po_display_name=?, packaging=?, "
                    "unit_mode=?, kg_per_dus=?, price_per_kg=?, warehouse=?, stock_info=?, "
                    "aliases_json=?, price_date=?, active=?, updated_at=? WHERE id=?",
                    vals + (int(pid),),
                )
                return self.get_product(int(pid))
            c = self.db.execute(
                "INSERT INTO products(vendor,catalog_name,po_display_name,packaging,unit_mode,"
                "kg_per_dus,price_per_kg,warehouse,stock_info,aliases_json,price_date,active,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                vals,
            )
            return self.get_product(int(c.lastrowid))

    def delete_product(self, product_id: int) -> bool:
        with self.db:
            c = self.db.execute("UPDATE products SET active=0, updated_at=? WHERE id=?", (_now_iso(), product_id))
        return c.rowcount > 0

    # ------------------------------------------------------------------ PO sequences (annual reset)
    def peek_next_sequence(self, vendor: str, year: int, scan_dirs: list[Path] | None = None) -> int:
        """Nomor urut surat berikutnya untuk (vendor, year); otomatis reset ke 1 pada tahun baru.

        Untuk Kertopaten, surat PO dan surat Pelunasan berbagi 1 counter tahunan yang sama.
        """
        import re as _re
        vendor = vendor.lower()
        row = self.db.execute(
            "SELECT last_seq FROM po_sequences WHERE vendor=? AND year=?", (vendor, year)
        ).fetchone()
        best = int(row["last_seq"]) if row else 0
        # Sinkronisasi dengan nomor PO yang sudah ada di tabel payments pada tahun yang sama
        for r in self.db.execute("SELECT po_id FROM payments WHERE vendor=?", (vendor,)).fetchall():
            m = _re.match(r"^(\d+)/[^/]+/[^/]+/(\d{4})$", r["po_id"] or "")
            if m and int(m.group(2)) == year:
                best = max(best, int(m.group(1)))
        for r in self.db.execute(
            "SELECT seq_number FROM po_documents WHERE vendor=? AND substr(po_date,1,4)=? AND seq_number IS NOT NULL",
            (vendor, str(year)),
        ).fetchall():
            best = max(best, int(r["seq_number"]))
        # Sinkronisasi dengan surat pelunasan (berbagi counter tahunan berdasarkan tahun settlement_date)
        for r in self.db.execute(
            "SELECT seq_number FROM settlement_documents WHERE vendor=? AND substr(settlement_date,1,4)=?",
            (vendor, str(year)),
        ).fetchall():
            best = max(best, int(r["seq_number"]))
        # Opsional: sinkronisasi ringan dengan file sm-XX di folder tahun tersebut agar tidak bentrok dengan file manual
        if scan_dirs and vendor == "kertopaten":
            sm_re = _re.compile(r"^sm-(\d+)\b", _re.I)
            for d in scan_dirs:
                dp = Path(d)
                if not dp.exists() or not dp.is_dir():
                    continue
                try:
                    for f in dp.iterdir():
                        if not f.is_file() or f.suffix.lower() not in (".doc", ".docx"):
                            continue
                        m = sm_re.match(f.name)
                        if m:
                            best = max(best, int(m.group(1)))
                except OSError:
                    continue
        return best + 1

    def commit_sequence(self, vendor: str, year: int, seq: int) -> None:
        vendor = vendor.lower()
        now = _now_iso()
        with self.db:
            row = self.db.execute(
                "SELECT last_seq FROM po_sequences WHERE vendor=? AND year=?", (vendor, year)
            ).fetchone()
            new_val = max(int(row["last_seq"]) if row else 0, int(seq))
            self.db.execute(
                "INSERT OR REPLACE INTO po_sequences(vendor,year,last_seq,updated_at) VALUES(?,?,?,?)",
                (vendor, year, new_val, now),
            )

    # ------------------------------------------------------------------ generated PO documents
    def save_po_document(self, doc: dict, items: list[dict]) -> int:
        now = _now_iso()
        with self.db:
            c = self.db.execute(
                "INSERT INTO po_documents(po_id,vendor,seq_number,po_date,pickup_date,driver_name,"
                "vehicle_no,warehouse,transport_mode,total_weight_kg,grand_total,generated_file_name,"
                "generated_file_path,source_photo_path,ocr_engine,ocr_raw_text,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    doc["po_id"], doc["vendor"], doc.get("seq_number"),
                    doc["po_date"], doc["pickup_date"], doc.get("driver_name", ""),
                    doc.get("vehicle_no", ""), doc.get("warehouse", ""),
                    doc.get("transport_mode", "SENDIRI"),
                    str(doc.get("total_weight_kg", "0")), str(doc.get("grand_total", "0")),
                    doc.get("generated_file_name", ""), doc.get("generated_file_path", ""),
                    doc.get("source_photo_path", ""), doc.get("ocr_engine", ""),
                    doc.get("ocr_raw_text", ""), now,
                ),
            )
            doc_id = int(c.lastrowid)
            for idx, it in enumerate(items, 1):
                self.db.execute(
                    "INSERT INTO po_line_items(po_doc_id,line_no,product_id,display_name,"
                    "packaging_label,qty_input,unit_input,kg_per_dus,total_kg,unit_price,"
                    "subtotal,match_confidence,raw_ocr_line) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        doc_id, idx, it.get("product_id"), it["display_name"],
                        it.get("packaging_label", ""), str(it["qty_input"]),
                        it["unit_input"], float(it.get("kg_per_dus") or 0),
                        str(it["total_kg"]), str(it["unit_price"]), str(it["subtotal"]),
                        float(it.get("match_confidence", 1.0)), it.get("raw_ocr_line", ""),
                    ),
                )
        return doc_id

    def _hydrate_po_doc(self, r) -> dict:
        items = self.db.execute(
            "SELECT * FROM po_line_items WHERE po_doc_id=? ORDER BY line_no", (r["id"],)
        ).fetchall()
        return {
            "id": int(r["id"]),
            "po_id": r["po_id"],
            "vendor": r["vendor"],
            "seq_number": r["seq_number"],
            "po_date": r["po_date"],
            "pickup_date": r["pickup_date"],
            "driver_name": r["driver_name"],
            "vehicle_no": r["vehicle_no"],
            "warehouse": r["warehouse"],
            "transport_mode": r["transport_mode"],
            "total_weight_kg": str(r["total_weight_kg"]),
            "grand_total": str(r["grand_total"]),
            "generated_file_name": r["generated_file_name"],
            "generated_file_path": r["generated_file_path"],
            "source_photo_path": r["source_photo_path"],
            "ocr_engine": r["ocr_engine"],
            "ocr_raw_text": r["ocr_raw_text"],
            "created_at": r["created_at"],
            "items": [dict(it) for it in items],
        }

    def list_po_documents(self, limit: int = 50) -> list[dict]:
        rows = self.db.execute(
            "SELECT * FROM po_documents ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._hydrate_po_doc(r) for r in rows]

    def get_po_document(self, doc_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM po_documents WHERE id=?", (doc_id,)).fetchone()
        return self._hydrate_po_doc(r) if r else None

    def get_po_document_by_po_id(self, po_id: str) -> dict | None:
        r = self.db.execute(
            "SELECT * FROM po_documents WHERE po_id=? ORDER BY id DESC LIMIT 1", (po_id,)
        ).fetchone()
        return self._hydrate_po_doc(r) if r else None

    def is_generated_file(self, file_name: str, resolved_path: str = "") -> bool:
        r = self.db.execute(
            "SELECT 1 FROM po_documents WHERE lower(generated_file_name)=lower(?) LIMIT 1",
            (file_name,),
        ).fetchone()
        if r is not None:
            return True
        if resolved_path:
            norm = os.path.normcase(resolved_path)
            for row in self.db.execute("SELECT generated_file_path FROM po_documents WHERE generated_file_path<>''").fetchall():
                if os.path.normcase(row["generated_file_path"]) == norm:
                    return True
        return False

    # ------------------------------------------------------------------ settlement documents (Pelunasan)
    @staticmethod
    def _row_to_settlement(r) -> dict:
        return {
            "id": int(r["id"]),
            "po_id": r["po_id"],
            "vendor": r["vendor"],
            "seq_number": int(r["seq_number"]),
            "settlement_no": r["settlement_no"],
            "settlement_date": r["settlement_date"],
            "mode": r["mode"],
            "po_total": str(r["po_total"]),
            "fees": json.loads(r["fees_json"] or "[]"),
            "fee_total": str(r["fee_total"]),
            "net_transfer": str(r["net_transfer"]),
            "file_name": r["file_name"],
            "file_path": r["file_path"],
            "items_source": r["items_source"] or "",
            "trigger_source": r["trigger_source"] or "auto_h3",
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def save_settlement_document(self, data: dict) -> dict:
        now = _now_iso()
        fees_json = json.dumps(data.get("fees") or [], ensure_ascii=False)
        with self.db:
            self.db.execute(
                "INSERT INTO settlement_documents("
                "po_id,vendor,seq_number,settlement_no,settlement_date,mode,po_total,"
                "fees_json,fee_total,net_transfer,file_name,file_path,items_source,"
                "trigger_source,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(po_id) DO UPDATE SET "
                "vendor=excluded.vendor, seq_number=excluded.seq_number, "
                "settlement_no=excluded.settlement_no, settlement_date=excluded.settlement_date, "
                "mode=excluded.mode, po_total=excluded.po_total, fees_json=excluded.fees_json, "
                "fee_total=excluded.fee_total, net_transfer=excluded.net_transfer, "
                "file_name=excluded.file_name, file_path=excluded.file_path, "
                "items_source=excluded.items_source, trigger_source=excluded.trigger_source, "
                "updated_at=excluded.updated_at",
                (
                    data["po_id"], data.get("vendor", "kertopaten"), int(data["seq_number"]),
                    data["settlement_no"], data["settlement_date"], data.get("mode", "regular"),
                    str(data["po_total"]), fees_json, str(data.get("fee_total", "0")),
                    str(data["net_transfer"]), data["file_name"], data["file_path"],
                    data.get("items_source", ""), data.get("trigger_source", "auto_h3"),
                    now, now,
                ),
            )
        return self.get_settlement_by_po(data["po_id"])

    def get_settlement_by_po(self, po_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM settlement_documents WHERE po_id=?", (po_id,)).fetchone()
        return self._row_to_settlement(r) if r else None

    def get_settlement(self, settlement_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM settlement_documents WHERE id=?", (settlement_id,)).fetchone()
        return self._row_to_settlement(r) if r else None

    def list_settlements(self, limit: int = 100) -> list[dict]:
        rows = self.db.execute(
            "SELECT * FROM settlement_documents ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._row_to_settlement(r) for r in rows]

    def settlement_map_by_po(self) -> dict[str, dict]:
        rows = self.db.execute("SELECT * FROM settlement_documents").fetchall()
        return {r["po_id"]: self._row_to_settlement(r) for r in rows}
