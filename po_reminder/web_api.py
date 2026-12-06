"""Self-hosted Web Workbench & REST API server berbasis stdlib ThreadingHTTPServer (zero extra deps)."""
from __future__ import annotations

import base64
import json
import logging
import mimetypes
import re
import shutil
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .cli import load_timezone
from .extract import SUPPORTED, find_soffice
from .ledger import Ledger
from .models import Payment, PurchaseOrder
from .reminders import (
    build_notifiers,
    format_html_message,
    format_message,
    run_reminders,
)
from .report import write_reports
from .scheduler import is_business_day, schedule
from .service import holidays_from, ingest, load_config
from .textutil import DAY_NAMES_ID, format_idr

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"
MAX_BODY_BYTES = 25 * 1024 * 1024  # 25 MB


def _safe_filename(name: str) -> str:
    base = Path(name).name
    clean = re.sub(r"[^\w.\- ()]", "_", base).strip(" .")
    return clean or "upload.bin"


def _payment_dict(p: Payment, today: date, attachments_count: int = 0) -> dict:
    days_left = (p.pay_date - today).days
    if p.status == "paid":
        urgency = "paid"
    elif days_left < 0:
        urgency = "overdue"
    elif days_left == 0:
        urgency = "due_today"
    elif days_left <= 7:
        urgency = "due_soon"
    else:
        urgency = "upcoming"
    return {
        "po_id": p.po_id,
        "vendor": p.vendor,
        "total": str(p.total),
        "total_num": float(p.total),
        "total_formatted": format_idr(p.total),
        "pickup_date": p.pickup_date.isoformat(),
        "raw_due": p.raw_due.isoformat(),
        "pay_date": p.pay_date.isoformat(),
        "pay_day": DAY_NAMES_ID[p.pay_date.weekday()],
        "adjustments": p.adjustments,
        "source_file": p.source_file,
        "status": p.status,
        "urgency": urgency,
        "days_left": days_left,
        "paid_at": p.paid_at,
        "payment_ref": p.payment_ref,
        "payment_method": p.payment_method,
        "notes": p.notes,
        "warnings": p.warnings,
        "attachments_count": attachments_count,
    }


def _toml_val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_val(x) for x in v) + "]"
    if isinstance(v, dict):
        items = ", ".join(f"{k} = {_toml_val(val)}" for k, val in v.items())
        return "{ " + items + " }"
    return json.dumps(str(v), ensure_ascii=False)


def dump_config_toml(cfg: dict) -> str:
    """Serialize konfigurasi dict kembali ke TOML yang rapi dan mudah dibaca."""
    lines = ["# Konfigurasi sistem pengingat pembayaran PO"]
    for k in ("timezone", "db_path", "report_dir", "log_dir", "attachment_dir"):
        if k in cfg:
            lines.append(f"{k} = {_toml_val(cfg[k])}")

    if "web" in cfg:
        lines.extend(["", "[web]"])
        for k, v in cfg["web"].items():
            lines.append(f"{k} = {_toml_val(v)}")

    if "inbox" in cfg:
        lines.extend(["", "[inbox]"])
        for k, v in cfg["inbox"].items():
            lines.append(f"{k} = {_toml_val(v)}")

    for vkey, vcfg in cfg.get("vendors", {}).items():
        lines.extend(["", f"[vendors.{vkey}]"])
        for k, v in vcfg.items():
            lines.append(f"{k} = {_toml_val(v)}")

    if "schedule" in cfg:
        lines.extend(["", "[schedule]"])
        for k, v in cfg["schedule"].items():
            lines.append(f"{k} = {_toml_val(v)}")

    if "reminders" in cfg:
        lines.extend(["", "[reminders]"])
        for k, v in cfg["reminders"].items():
            lines.append(f"{k} = {_toml_val(v)}")

    for nkey, ncfg in cfg.get("notifiers", {}).items():
        lines.extend(["", f"[notifiers.{nkey}]"])
        for k, v in ncfg.items():
            lines.append(f"{k} = {_toml_val(v)}")

    return "\n".join(lines) + "\n"


class AppContext:
    """State bersama untuk HTTP server (thread-safe via lock pada operasi tulis/config)."""

    def __init__(self, cfg_path: Path):
        self.cfg_path = Path(cfg_path).resolve()
        self.root = self.cfg_path.parent
        self.lock = threading.RLock()
        self.cfg = load_config(self.cfg_path)
        self.tz = load_timezone(self.cfg.get("timezone", "Asia/Jakarta"))
        db_raw = self.cfg.get("db_path", "data/po_reminder.db")
        db_path = Path(db_raw) if Path(db_raw).is_absolute() else (self.root / db_raw)
        self.ledger = Ledger(db_path)

    def today(self) -> date:
        return datetime.now(self.tz).date()

    def reload_config(self) -> dict:
        with self.lock:
            self.cfg = load_config(self.cfg_path)
            self.tz = load_timezone(self.cfg.get("timezone", "Asia/Jakarta"))
            return self.cfg

    def attachment_dir(self) -> Path:
        raw = self.cfg.get("attachment_dir", "data/attachments")
        p = Path(raw) if Path(raw).is_absolute() else (self.root / raw)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def report_dir(self) -> Path:
        raw = self.cfg.get("report_dir", "reports")
        p = Path(raw) if Path(raw).is_absolute() else (self.root / raw)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def inbox_dir(self) -> Path:
        p = self.root / "inbox"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def close(self) -> None:
        self.ledger.close()


def _build_dashboard(ctx: AppContext) -> dict:
    today = ctx.today()
    pays = ctx.ledger.all()
    reviews = ctx.ledger.list_review_items("pending")

    overdue = [p for p in pays if p.status == "scheduled" and p.pay_date < today]
    due_today = [p for p in pays if p.status == "scheduled" and p.pay_date == today]
    due_7d = [p for p in pays if p.status == "scheduled" and today <= p.pay_date <= today + timedelta(days=7)]
    month_sched = [p for p in pays if p.status == "scheduled"
                   and p.pay_date.year == today.year and p.pay_date.month == today.month]
    paid = [p for p in pays if p.status == "paid"]

    # Cashflow 30 hari ke depan (bucket harian)
    buckets: dict[str, Decimal] = {}
    counts: dict[str, int] = {}
    for offset in range(30):
        d = today + timedelta(days=offset)
        key = d.isoformat()
        buckets[key] = Decimal(0)
        counts[key] = 0
    for p in pays:
        if p.status == "scheduled":
            k = p.pay_date.isoformat()
            if k in buckets:
                buckets[k] += p.total
                counts[k] += 1

    cashflow_30d = [
        {
            "date": k,
            "label": k[5:],
            "total": float(v),
            "formatted": format_idr(v),
            "count": counts[k],
        }
        for k, v in buckets.items()
    ]

    # Ringkasan vendor
    vmap: dict[str, dict] = {}
    for p in pays:
        entry = vmap.setdefault(p.vendor, {
            "vendor": p.vendor, "scheduled_count": 0, "paid_count": 0,
            "scheduled_total": Decimal(0), "paid_total": Decimal(0),
        })
        if p.status == "paid":
            entry["paid_count"] += 1
            entry["paid_total"] += p.total
        else:
            entry["scheduled_count"] += 1
            entry["scheduled_total"] += p.total

    vendors_summary = [
        {
            "vendor": v["vendor"],
            "scheduled_count": v["scheduled_count"],
            "paid_count": v["paid_count"],
            "scheduled_total": float(v["scheduled_total"]),
            "scheduled_formatted": format_idr(v["scheduled_total"]),
            "paid_total": float(v["paid_total"]),
            "paid_formatted": format_idr(v["paid_total"]),
        }
        for v in sorted(vmap.values(), key=lambda x: x["scheduled_total"], reverse=True)
    ]

    urgent = sorted(
        [p for p in pays if p.status == "scheduled"],
        key=lambda x: (x.pay_date, x.po_id),
    )[:8]

    notifiers_active = [n.name for n in build_notifiers(ctx.cfg)]
    return {
        "today": today.isoformat(),
        "today_label": f"{DAY_NAMES_ID[today.weekday()]}, {today.isoformat()}",
        "kpi": {
            "overdue_count": len(overdue),
            "overdue_total": float(sum((p.total for p in overdue), Decimal(0))),
            "overdue_formatted": format_idr(sum((p.total for p in overdue), Decimal(0))),
            "due_today_count": len(due_today),
            "due_7d_count": len(due_7d),
            "due_7d_total": float(sum((p.total for p in due_7d), Decimal(0))),
            "due_7d_formatted": format_idr(sum((p.total for p in due_7d), Decimal(0))),
            "month_count": len(month_sched),
            "month_total": float(sum((p.total for p in month_sched), Decimal(0))),
            "month_formatted": format_idr(sum((p.total for p in month_sched), Decimal(0))),
            "paid_count": len(paid),
            "paid_total": float(sum((p.total for p in paid), Decimal(0))),
            "paid_formatted": format_idr(sum((p.total for p in paid), Decimal(0))),
            "review_count": len(reviews),
            "total_orders": len(pays),
        },
        "cashflow_30d": cashflow_30d,
        "vendors_summary": vendors_summary,
        "urgent": [_payment_dict(p, today) for p in urgent],
        "health": {
            "libreoffice": bool(find_soffice()),
            "pdftotext": bool(shutil.which("pdftotext")),
            "notifiers": notifiers_active,
            "max_per_day": int(ctx.cfg.get("schedule", {}).get("max_per_day", 1)),
            "timezone": ctx.cfg.get("timezone", "Asia/Jakarta"),
        },
    }


def make_handler(ctx: AppContext):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.info("HTTP %s - %s", self.address_string(), fmt % args)

        def _send_json(self, data: dict | list, status: int = 200) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, data: bytes, content_type: str, download_name: str | None = None,
                        status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if download_name:
                self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_BODY_BYTES:
                raise ValueError("Ukuran payload melebihi batas maksimum 25 MB.")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        # ------------------------------------------------------------------ GET
        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path == "/" or path == "/index.html":
                    return self._serve_static("index.html")
                if path.startswith("/assets/"):
                    return self._serve_static(path[len("/assets/"):])

                if path == "/api/dashboard":
                    with ctx.lock:
                        return self._send_json(_build_dashboard(ctx))

                if path == "/api/payments":
                    status_f = qs.get("status", [None])[0]
                    vendor_f = qs.get("vendor", [None])[0]
                    q = (qs.get("q", [""])[0] or "").strip().lower()
                    today = ctx.today()
                    with ctx.lock:
                        pays = ctx.ledger.all()
                        out = []
                        for p in pays:
                            d = _payment_dict(p, today, len(ctx.ledger.list_attachments(p.po_id)))
                            if status_f and status_f != "all":
                                if status_f == "overdue" and d["urgency"] != "overdue":
                                    continue
                                if status_f in ("scheduled", "paid") and p.status != status_f:
                                    continue
                            if vendor_f and vendor_f != "all" and p.vendor != vendor_f:
                                continue
                            if q and q not in p.po_id.lower() and q not in p.vendor.lower() and q not in p.source_file.lower():
                                continue
                            out.append(d)
                    return self._send_json({"payments": out, "today": today.isoformat()})

                if path == "/api/payments/detail":
                    po_id = qs.get("po_id", [""])[0]
                    if not po_id:
                        return self._send_json({"error": "Parameter po_id wajib diisi."}, 400)
                    today = ctx.today()
                    with ctx.lock:
                        p = ctx.ledger.get(po_id)
                        if not p:
                            return self._send_json({"error": f"PO {po_id} tidak ditemukan."}, 404)
                        atts = ctx.ledger.list_attachments(po_id)
                        hist = ctx.ledger.reminder_history(po_id)
                        audits = ctx.ledger.list_audit_logs(limit=25, entity_id=po_id)
                    return self._send_json({
                        "payment": _payment_dict(p, today, len(atts)),
                        "attachments": [
                            {"id": a.id, "kind": a.kind, "file_name": a.file_name, "uploaded_at": a.uploaded_at}
                            for a in atts
                        ],
                        "reminders": hist,
                        "audit_logs": [
                            {"id": a.id, "action": a.action, "actor": a.actor, "payload": a.payload, "created_at": a.created_at}
                            for a in audits
                        ],
                    })

                if path.startswith("/api/attachments/"):
                    aid = int(path.rsplit("/", 1)[-1])
                    with ctx.lock:
                        att = ctx.ledger.get_attachment(aid)
                    if not att:
                        return self._send_json({"error": "Lampiran tidak ditemukan."}, 404)
                    fp = Path(att.file_path).resolve()
                    att_root = ctx.attachment_dir().resolve()
                    if not fp.is_relative_to(att_root) or not fp.exists():
                        return self._send_json({"error": "File lampiran tidak tersedia."}, 404)
                    ctype, _ = mimetypes.guess_type(att.file_name)
                    return self._send_bytes(fp.read_bytes(), ctype or "application/octet-stream",
                                            download_name=att.file_name)

                if path == "/api/review":
                    st = qs.get("status", ["pending"])[0]
                    with ctx.lock:
                        items = ctx.ledger.list_review_items(None if st == "all" else st)
                    return self._send_json({
                        "items": [
                            {
                                "id": it.id, "file_name": it.file_name, "source_path": it.source_path,
                                "raw_text": it.raw_text, "error_message": it.error_message,
                                "extracted": it.extracted, "status": it.status,
                                "created_at": it.created_at, "resolved_at": it.resolved_at,
                            }
                            for it in items
                        ]
                    })

                if path == "/api/reports/download":
                    fmt = qs.get("format", ["xlsx"])[0].lower()
                    today = ctx.today()
                    with ctx.lock:
                        csv_p, xlsx_p = write_reports(ctx.ledger.all(), ctx.report_dir(), today)
                    target = csv_p if fmt == "csv" else xlsx_p
                    if not target or not target.exists():
                        return self._send_json({"error": "Gagal membuat file laporan."}, 500)
                    ctype = "text/csv; charset=utf-8" if fmt == "csv" else (
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                    return self._send_bytes(target.read_bytes(), ctype, download_name=target.name)

                if path == "/api/settings":
                    with ctx.lock:
                        cfg = ctx.cfg
                    return self._send_json({
                        "timezone": cfg.get("timezone", "Asia/Jakarta"),
                        "vendors": cfg.get("vendors", {}),
                        "schedule": cfg.get("schedule", {}),
                        "reminders": cfg.get("reminders", {}),
                        "inbox": cfg.get("inbox", {}),
                        "notifiers": {
                            k: {nk: nv for nk, nv in v.items() if "password" not in nk.lower() or nk.endswith("_env")}
                            for k, v in cfg.get("notifiers", {}).items()
                        },
                    })

                if path == "/api/audit":
                    limit = min(200, int(qs.get("limit", ["80"])[0]))
                    with ctx.lock:
                        logs = ctx.ledger.list_audit_logs(limit=limit)
                    return self._send_json({
                        "logs": [
                            {"id": a.id, "entity_id": a.entity_id, "action": a.action,
                             "actor": a.actor, "payload": a.payload, "created_at": a.created_at}
                            for a in logs
                        ]
                    })

                return self._send_json({"error": "Endpoint tidak ditemukan."}, 404)
            except Exception as e:
                log.exception("GET %s error", path)
                return self._send_json({"error": str(e)}, 500)

        # ------------------------------------------------------------------ POST
        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()

                if path == "/api/payments/manual":
                    return self._handle_manual_po(body)

                if path == "/api/payments/reschedule":
                    po_id = str(body.get("po_id", "")).strip()
                    new_dt = date.fromisoformat(str(body.get("pay_date", "")).strip())
                    reason = str(body.get("reason", "")).strip()
                    hols = holidays_from(ctx.cfg)
                    if not is_business_day(new_dt, hols) and not body.get("force"):
                        return self._send_json({
                            "error": f"{new_dt.isoformat()} adalah akhir pekan atau hari libur nasional.",
                            "code": "non_business_day",
                        }, 400)
                    with ctx.lock:
                        updated = ctx.ledger.reschedule(po_id, new_dt, reason, actor="web")
                    if not updated:
                        return self._send_json({"error": f"PO {po_id} tidak ditemukan."}, 404)
                    return self._send_json({"payment": _payment_dict(updated, ctx.today())})

                if path == "/api/payments/mark-paid":
                    po_id = str(body.get("po_id", "")).strip()
                    paid_at = body.get("paid_at") or None
                    payment_ref = (body.get("payment_ref") or "").strip() or None
                    payment_method = (body.get("payment_method") or "").strip() or None
                    notes = (body.get("notes") or "").strip() or None
                    with ctx.lock:
                        ok = ctx.ledger.mark_paid(po_id, paid_at=paid_at, payment_ref=payment_ref,
                                                  payment_method=payment_method, notes=notes, actor="web")
                        if not ok:
                            return self._send_json({"error": f"PO {po_id} tidak ditemukan."}, 404)
                        att_info = None
                        if body.get("proof_file_name") and body.get("proof_file_b64"):
                            fname = _safe_filename(body["proof_file_name"])
                            raw_bytes = base64.b64decode(body["proof_file_b64"])
                            safe_po = re.sub(r"[^\w\-]", "_", po_id)
                            dest = ctx.attachment_dir() / f"{safe_po}_{int(datetime.now().timestamp())}_{fname}"
                            dest.write_bytes(raw_bytes)
                            att = ctx.ledger.add_attachment(po_id, "payment_proof", fname, str(dest))
                            att_info = {"id": att.id, "file_name": att.file_name}
                        p = ctx.ledger.get(po_id)
                    return self._send_json({"payment": _payment_dict(p, ctx.today()), "attachment": att_info})

                if path == "/api/payments/mark-unpaid":
                    po_id = str(body.get("po_id", "")).strip()
                    with ctx.lock:
                        ok = ctx.ledger.mark_unpaid(po_id, actor="web")
                    if not ok:
                        return self._send_json({"error": f"PO {po_id} tidak ditemukan."}, 404)
                    return self._send_json({"ok": True})

                if path == "/api/payments/cancel":
                    po_id = str(body.get("po_id", "")).strip()
                    with ctx.lock:
                        ex = ctx.ledger.get(po_id)
                        if not ex:
                            return self._send_json({"error": f"PO {po_id} tidak ditemukan."}, 404)
                        ctx.ledger.delete(po_id, actor="web")
                    return self._send_json({"ok": True})

                if path == "/api/ingest/scan":
                    include_old = bool(body.get("include_old", False))
                    today = ctx.today()
                    with ctx.lock:
                        res = ingest([], ctx.ledger, ctx.cfg, today=today, include_old=include_old)
                        write_reports(ctx.ledger.all(), ctx.report_dir(), today)
                    return self._send_json({
                        "scheduled": [_payment_dict(p, today) for p in res.scheduled],
                        "unchanged": res.unchanged,
                        "warnings": [{"file": f, "message": w} for f, w in res.warnings],
                        "failed": [{"file": f, "error": e} for f, e in res.failed],
                    })

                if path == "/api/ingest/upload":
                    files = body.get("files", [])
                    if not files:
                        return self._send_json({"error": "Tidak ada file yang diunggah."}, 400)
                    saved_paths: list[Path] = []
                    inbox = ctx.inbox_dir()
                    for item in files:
                        fname = _safe_filename(str(item.get("name", "")))
                        ext = Path(fname).suffix.lower()
                        if ext not in SUPPORTED:
                            return self._send_json({"error": f"Format file {fname} tidak didukung ({ext})."}, 400)
                        raw = base64.b64decode(item["content_b64"])
                        target = inbox / fname
                        target.write_bytes(raw)
                        saved_paths.append(target)
                    today = ctx.today()
                    with ctx.lock:
                        res = ingest(saved_paths, ctx.ledger, ctx.cfg, today=today, include_old=True)
                        write_reports(ctx.ledger.all(), ctx.report_dir(), today)
                    return self._send_json({
                        "scheduled": [_payment_dict(p, today) for p in res.scheduled],
                        "unchanged": res.unchanged,
                        "warnings": [{"file": f, "message": w} for f, w in res.warnings],
                        "failed": [{"file": f, "error": e} for f, e in res.failed],
                    })

                if path == "/api/review/resolve":
                    item_id = int(body.get("id", 0))
                    action = str(body.get("action", "approve"))
                    if action == "dismiss":
                        with ctx.lock:
                            ctx.ledger.resolve_review_item(item_id, "dismissed")
                            ctx.ledger.log_audit(f"review:{item_id}", "review_dismissed", "web", {})
                        return self._send_json({"ok": True})
                    resp = self._schedule_manual_po(body, review_id=item_id)
                    return self._send_json(resp, 200)

                if path == "/api/reminders/run":
                    send = bool(body.get("send", False))
                    today = ctx.today()
                    dash_url = ctx.cfg.get("web", {}).get("dashboard_url", "")
                    with ctx.lock:
                        run = run_reminders(ctx.ledger, build_notifiers(ctx.cfg), today,
                                            ctx.cfg["reminders"]["lead_days"],
                                            holidays_from(ctx.cfg), send=send, dashboard_url=dash_url)
                    subj, txt = format_message(run.reminders, today) if run.reminders else ("", "Tidak ada pengingat yang jatuh tempo.")
                    html_preview = format_html_message(run.reminders, today, dashboard_url=dash_url) if run.reminders else ""
                    return self._send_json({
                        "count": len(run.reminders),
                        "sent_channels": list(run.sent_channels),
                        "failed_channels": list(run.failed_channels),
                        "subject": subj,
                        "preview_text": txt,
                        "preview_html": html_preview,
                    })

                if path == "/api/reminders/test":
                    today = ctx.today()
                    results = []
                    for n in build_notifiers(ctx.cfg):
                        try:
                            n.send("[PO] Tes notifikasi", f"Tes dari Web Workbench PO Reminder pada {today}.")
                            results.append({"channel": n.name, "ok": True, "error": None})
                        except Exception as e:
                            results.append({"channel": n.name, "ok": False, "error": str(e)})
                    return self._send_json({"results": results})

                if path == "/api/settings":
                    with ctx.lock:
                        new_cfg = dict(ctx.cfg)
                        if "vendors" in body and isinstance(body["vendors"], dict):
                            new_cfg["vendors"] = body["vendors"]
                        if "schedule" in body and isinstance(body["schedule"], dict):
                            # validasi tanggal libur
                            for h in body["schedule"].get("holidays", []):
                                date.fromisoformat(h)
                            new_cfg["schedule"] = {
                                "holidays": body["schedule"].get("holidays", []),
                                "max_per_day": max(1, int(body["schedule"].get("max_per_day", 1))),
                            }
                        if "reminders" in body and isinstance(body["reminders"], dict):
                            leads = sorted({int(x) for x in body["reminders"].get("lead_days", [7, 3, 1, 0])}, reverse=True)
                            new_cfg["reminders"] = {"lead_days": leads}
                        if "inbox" in body and isinstance(body["inbox"], dict):
                            new_cfg["inbox"] = body["inbox"]
                        ctx.cfg_path.write_text(dump_config_toml(new_cfg), encoding="utf-8")
                        ctx.reload_config()
                        ctx.ledger.log_audit("config", "settings_updated", "web", {
                            "max_per_day": new_cfg.get("schedule", {}).get("max_per_day", 1),
                            "vendors": list(new_cfg.get("vendors", {}).keys()),
                        })
                    return self._send_json({"ok": True})

                if path == "/api/backup":
                    ts = datetime.now(ctx.tz).strftime("%Y%m%d_%H%M%S")
                    dest = ctx.root / "backups" / f"po_reminder_{ts}.db"
                    with ctx.lock:
                        ctx.ledger.backup(dest)
                        ctx.ledger.log_audit("database", "backup_created", "web", {"file": dest.name})
                    return self._send_json({"ok": True, "file": dest.name})

                return self._send_json({"error": "Endpoint tidak ditemukan."}, 404)
            except (ValueError, KeyError, InvalidOperation) as e:
                return self._send_json({"error": str(e)}, 400)
            except Exception as e:
                log.exception("POST %s error", path)
                return self._send_json({"error": str(e)}, 500)

        def _schedule_manual_po(self, body: dict, review_id: int | None = None) -> dict:
            po_id = str(body.get("po_id", "")).strip()
            vendor = str(body.get("vendor", "")).strip().lower()
            if not po_id:
                raise ValueError("Nomor PO wajib diisi.")
            if vendor not in ctx.cfg["vendors"]:
                raise ValueError(f"Vendor '{vendor}' tidak terdaftar di konfigurasi.")
            total = Decimal(str(body.get("total", "0")).replace(".", "").replace(",", "").strip())
            if total <= 0:
                raise ValueError("Total nominal PO harus lebih dari 0.")
            pickup = date.fromisoformat(str(body.get("pickup_date", "")).strip())
            source_file = str(body.get("source_file", "input-manual")).strip()

            po = PurchaseOrder(po_id, vendor, total, pickup, source_file)
            days = {v: c["payment_days"] for v, c in ctx.cfg["vendors"].items()}
            max_per_day = int(ctx.cfg.get("schedule", {}).get("max_per_day", 1))
            with ctx.lock:
                occupied = ctx.ledger.occupied_dates(exclude_po={po_id})
                pay = schedule([po], days, holidays_from(ctx.cfg), occupied, max_per_day=max_per_day)[0]
                ctx.ledger.replace_payment_atomic(pay, actor="web")
                if review_id is not None:
                    ctx.ledger.resolve_review_item(review_id, "resolved")
                    ctx.ledger.log_audit(po_id, "review_approved", "web", {"review_id": review_id})
            return {"payment": _payment_dict(pay, ctx.today())}

        def _handle_manual_po(self, body: dict):
            return self._send_json(self._schedule_manual_po(body), 201)

        def _serve_static(self, rel_path: str) -> None:
            target = (WEB_DIR / rel_path).resolve()
            if not target.is_relative_to(WEB_DIR.resolve()) or not target.exists():
                return self._send_json({"error": "Asset tidak ditemukan."}, 404)
            ctype, _ = mimetypes.guess_type(str(target))
            self._send_bytes(target.read_bytes(), ctype or "application/octet-stream")

    return Handler


def create_server(cfg_path: str | Path, host: str = "127.0.0.1", port: int = 8000) -> tuple[ThreadingHTTPServer, AppContext]:
    ctx = AppContext(Path(cfg_path))
    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    return server, ctx


def run_server(cfg_path: str | Path, host: str = "127.0.0.1", port: int = 8000) -> None:
    server, ctx = create_server(cfg_path, host=host, port=port)
    print(f"PO Reminder Workbench berjalan di http://{host}:{port}")
    print("Tekan Ctrl+C untuk berhenti.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nMenghentikan server...")
    finally:
        server.server_close()
        ctx.close()
