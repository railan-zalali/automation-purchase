"""Sistem pengingat: menentukan pengingat yang jatuh tempo + pengiriman multi-kanal (HTML Email, Webhook, Console)."""
from __future__ import annotations

import html
import json
import logging
import os
import re
import smtplib
import ssl
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from email.message import EmailMessage

from .ledger import Ledger
from .scheduler import previous_business_day
from .textutil import DAY_NAMES_ID, format_idr

log = logging.getLogger(__name__)
_ENV_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass
class Reminder:
    po_id: str
    vendor: str
    total: object
    pay_date: date
    kind: str                 # "T-7" | "T-0" | "OVERDUE@2026-12-08"
    days_left: int
    superseded: tuple[str, ...] = ()   # lead lama yang terlewat -> ditandai selesai bersama ini


@dataclass
class ReminderRun:
    """Hasil run: tetap bisa dipakai seperti list, plus info kanal yang gagal."""
    reminders: list[Reminder] = field(default_factory=list)
    sent_channels: tuple[str, ...] = ()
    failed_channels: tuple[str, ...] = ()

    def __iter__(self):
        return iter(self.reminders)

    def __len__(self):
        return len(self.reminders)

    def __getitem__(self, i):
        return self.reminders[i]

    def __bool__(self):
        return bool(self.reminders)

    def __eq__(self, other):
        if isinstance(other, ReminderRun):
            return self.reminders == other.reminders
        if isinstance(other, list):
            return self.reminders == other
        return NotImplemented


def trigger_date(pay_date: date, lead: int, holidays=frozenset()) -> date:
    """Pengingat jatuh di hari kerja pada/sebelum (tgl bayar - lead)."""
    return previous_business_day(pay_date - timedelta(days=lead), holidays)


def collect_due(ledger: Ledger, today: date, lead_days: list[int], holidays=frozenset()) -> list[Reminder]:
    """Idempoten & tahan telat: satu pengingat per PO per hari.

    Jika beberapa lead jatuh pada hari yang sama, kirim lead paling awal (mis. T-3) dan
    tandai sisanya `superseded`. Jika job telat, fallback ke lead paling mendesak.
    """
    out: list[Reminder] = []
    for p in ledger.all("scheduled"):
        sent = ledger.sent_kinds(p.po_id)
        left = (p.pay_date - today).days
        if left < 0:
            kind = f"OVERDUE@{today.isoformat()}"       # ulangi tiap hari sampai ditandai lunas
            if kind not in sent:
                out.append(Reminder(p.po_id, p.vendor, p.total, p.pay_date, kind, left))
            continue
        eligible = [l for l in lead_days if trigger_date(p.pay_date, l, holidays) <= today]
        if not eligible:
            continue
        today_leads = [l for l in eligible if trigger_date(p.pay_date, l, holidays) == today]
        urgent = max(today_leads) if today_leads else min(eligible)
        kind = f"T-{urgent}"
        if kind in sent:
            continue
        older = tuple(f"T-{l}" for l in eligible if l != urgent and f"T-{l}" not in sent)
        out.append(Reminder(p.po_id, p.vendor, p.total, p.pay_date, kind, left, older))
    return sorted(out, key=lambda r: (r.pay_date, r.po_id))


def format_message(rems: list[Reminder], today: date, settlement_map: dict[str, dict] | None = None) -> tuple[str, str]:
    overdue = sum(r.days_left < 0 for r in rems)
    subject = f"[PO] {len(rems)} pengingat pembayaran" + (f" ({overdue} TERLAMBAT)" if overdue else "")
    lines = [f"Pengingat pembayaran PO - {DAY_NAMES_ID[today.weekday()]}, {today.isoformat()}", ""]
    grand_total = Decimal(0)
    smap = settlement_map or {}
    for r in rems:
        grand_total += Decimal(str(r.total))
        if r.days_left < 0:
            when = f"TERLAMBAT {-r.days_left} hari"
        elif r.days_left == 0:
            when = "HARI INI"
        else:
            when = f"{r.days_left} hari lagi"
        st = smap.get(r.po_id)
        st_note = f" | Surat Pelunasan: {st['file_name']}" if st else ""
        lines.append(f"- {r.vendor.upper()} | PO {r.po_id} | Rp {r.total:,.0f} | bayar "
                     f"{DAY_NAMES_ID[r.pay_date.weekday()]} {r.pay_date.isoformat()} ({when}){st_note}")
    if rems:
        lines.extend(["", f"Total kewajiban dalam pengingat ini: {format_idr(grand_total)}"])
    return subject, "\n".join(lines)


def format_html_message(rems: list[Reminder], today: date, dashboard_url: str = "",
                        settlement_map: dict[str, dict] | None = None) -> str:
    """Render HTML email responsif dengan tabel rapi, badge urgensi, dan ringkasan total."""
    grand_total = sum((Decimal(str(r.total)) for r in rems), Decimal(0))
    overdue_count = sum(r.days_left < 0 for r in rems)
    smap = settlement_map or {}
    rows_html = []
    for r in rems:
        if r.days_left < 0:
            badge_bg, badge_fg, label = "#FEF2F2", "#DC2626", f"TERLAMBAT {-r.days_left} HARI"
        elif r.days_left == 0:
            badge_bg, badge_fg, label = "#FFFBEB", "#D97706", "JATUH TEMPO HARI INI"
        else:
            badge_bg, badge_fg, label = "#EFF6FF", "#2563EB", f"{r.days_left} HARI LAGI"
        st = smap.get(r.po_id)
        st_html = (
            f"<div style='margin-top:4px;font-size:11px;color:#047857;'>"
            f"Pelunasan siap: {html.escape(st['file_name'])}</div>"
            if st else ""
        )
        rows_html.append(
            f"<tr>"
            f"<td style='padding:12px 14px;border-bottom:1px solid #E5E7EB;font-weight:600;color:#111827;'>{html.escape(r.vendor.title())}</td>"
            f"<td style='padding:12px 14px;border-bottom:1px solid #E5E7EB;font-family:Consolas,monospace;color:#374151;'>{html.escape(r.po_id)}{st_html}</td>"
            f"<td style='padding:12px 14px;border-bottom:1px solid #E5E7EB;color:#374151;'>{DAY_NAMES_ID[r.pay_date.weekday()]}, {r.pay_date.isoformat()}</td>"
            f"<td style='padding:12px 14px;border-bottom:1px solid #E5E7EB;text-align:right;font-family:Consolas,monospace;font-weight:600;color:#111827;'>{html.escape(format_idr(r.total))}</td>"
            f"<td style='padding:12px 14px;border-bottom:1px solid #E5E7EB;text-align:center;'>"
            f"<span style='display:inline-block;padding:4px 10px;border-radius:999px;font-size:11px;font-weight:700;background:{badge_bg};color:{badge_fg};'>{label}</span>"
            f"</td></tr>"
        )
    cta = ""
    if dashboard_url:
        cta = (
            f"<div style='margin-top:24px;'>"
            f"<a href='{html.escape(dashboard_url)}' style='display:inline-block;padding:11px 20px;background:#102A23;"
            f"color:#FFFFFF;text-decoration:none;border-radius:8px;font-weight:600;font-size:14px;'>"
            f"Buka Dashboard PO Reminder &rarr;</a></div>"
        )
    banner_color = "#991B1B" if overdue_count else "#102A23"
    return (
        "<!DOCTYPE html><html><body style='margin:0;padding:24px;background:#F7F5F0;"
        "font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;color:#111827;'>"
        "<div style='max-width:720px;margin:0 auto;background:#FFFFFF;border-radius:12px;"
        "overflow:hidden;border:1px solid #E5E7EB;box-shadow:0 4px 16px rgba(16,42,35,0.06);'>"
        f"<div style='background:{banner_color};color:#FFFFFF;padding:22px 26px;'>"
        "<div style='font-size:12px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.85;'>"
        "Sistem Pengingat Pembayaran PO</div>"
        f"<h1 style='margin:6px 0 0;font-size:20px;font-weight:700;'>"
        f"{len(rems)} Pembayaran Memerlukan Perhatian</h1>"
        f"<div style='margin-top:4px;font-size:13px;opacity:0.9;'>"
        f"{DAY_NAMES_ID[today.weekday()]}, {today.isoformat()} &bull; Total: {html.escape(format_idr(grand_total))}</div>"
        "</div>"
        "<div style='padding:22px 26px;'>"
        "<table style='width:100%;border-collapse:collapse;font-size:13px;'>"
        "<thead><tr style='background:#F9FAFB;text-align:left;'>"
        "<th style='padding:10px 14px;border-bottom:2px solid #E5E7EB;color:#6B7280;font-size:11px;text-transform:uppercase;'>Vendor</th>"
        "<th style='padding:10px 14px;border-bottom:2px solid #E5E7EB;color:#6B7280;font-size:11px;text-transform:uppercase;'>No. PO</th>"
        "<th style='padding:10px 14px;border-bottom:2px solid #E5E7EB;color:#6B7280;font-size:11px;text-transform:uppercase;'>Tanggal Bayar</th>"
        "<th style='padding:10px 14px;border-bottom:2px solid #E5E7EB;color:#6B7280;font-size:11px;text-transform:uppercase;text-align:right;'>Total</th>"
        "<th style='padding:10px 14px;border-bottom:2px solid #E5E7EB;color:#6B7280;font-size:11px;text-transform:uppercase;text-align:center;'>Status</th>"
        "</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        f"<tfoot><tr><td colspan='3' style='padding:14px;font-weight:700;text-align:right;color:#374151;'>TOTAL KEWAJIBAN</td>"
        f"<td style='padding:14px;text-align:right;font-family:Consolas,monospace;font-weight:700;font-size:15px;color:#102A23;'>{html.escape(format_idr(grand_total))}</td>"
        "<td></td></tr></tfoot></table>"
        f"{cta}"
        "<p style='margin-top:24px;font-size:12px;color:#6B7280;'>"
        "Setelah pembayaran dilakukan, tandai lunas di Dashboard atau jalankan <code>python -m po_reminder mark-paid &lt;NO_PO&gt;</code>."
        "</p></div></div></body></html>"
    )


# ----------------------------------------------------------------------------- kanal notifikasi
class Notifier:
    name = "base"
    is_diagnostic = False  # True untuk console: tidak boleh menandai delivery sukses jika kanal nyata gagal

    def send(self, subject: str, body: str, html_body: str | None = None) -> None:
        raise NotImplementedError


class ConsoleNotifier(Notifier):
    name = "console"
    is_diagnostic = True

    def send(self, subject, body, html_body=None):
        print(f"\n=== {subject} ===\n{body}\n")


def _env(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name!r} belum diisi") from None


def _expand_env(value: str) -> str:
    return _ENV_PLACEHOLDER.sub(lambda m: _env(m.group(1)), value)


class EmailNotifier(Notifier):
    name = "email"

    def __init__(self, cfg):
        self.cfg = cfg

    def send(self, subject, body, html_body=None):
        c = self.cfg
        # Resolve kredensial SEBELUM koneksi agar salah konfigurasi gagal cepat.
        user, password = _env(c["user_env"]), _env(c["password_env"])
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, c["from"], ", ".join(c["to"])
        msg.set_content(body)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        host = c["smtp_host"]
        use_tls = bool(c.get("use_tls", False))
        port = int(c.get("smtp_port", 587 if use_tls else 465))
        ctx = ssl.create_default_context()
        if use_tls:
            with smtplib.SMTP(host, port, timeout=30) as s:
                s.ehlo()
                s.starttls(context=ctx)
                s.ehlo()
                s.login(user, password)
                s.send_message(msg)
        else:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
                s.login(user, password)
                s.send_message(msg)


class WebhookNotifier(Notifier):
    name = "webhook"

    def __init__(self, cfg):
        self.cfg = cfg

    def send(self, subject, body, html_body=None):
        payload = dict(self.cfg.get("extra", {}))
        payload[self.cfg.get("text_field", "text")] = f"{subject}\n\n{body}"
        headers = {"Content-Type": "application/json"}
        for k, v in self.cfg.get("headers", {}).items():
            headers[k] = _expand_env(str(v))
        req = urllib.request.Request(_env(self.cfg["url_env"]), json.dumps(payload).encode(), headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status >= 300:
                raise RuntimeError(f"Webhook HTTP {r.status}")


def build_notifiers(cfg: dict) -> list[Notifier]:
    n = cfg.get("notifiers", {})
    out: list[Notifier] = []
    if n.get("console", {}).get("enabled", True):
        out.append(ConsoleNotifier())
    if n.get("email", {}).get("enabled"):
        out.append(EmailNotifier(n["email"]))
    if n.get("webhook", {}).get("enabled"):
        out.append(WebhookNotifier(n["webhook"]))
    return out


def _send_compat(n: Notifier, subject: str, body: str, html_body: str | None) -> None:
    try:
        n.send(subject, body, html_body=html_body)
    except TypeError:
        # Backward compatibility untuk subclass Notifier lama dengan signature send(subject, body)
        n.send(subject, body)


def run_reminders(ledger: Ledger, notifiers: list[Notifier], today: date, lead_days: list[int],
                  holidays=frozenset(), send: bool = True, dashboard_url: str = "") -> ReminderRun:
    """send=False -> dry-run: hanya tampilkan, tidak dikirim & tidak dicatat."""
    rems = collect_due(ledger, today, lead_days, holidays)
    if not rems:
        log.info("Tidak ada pengingat yang jatuh tempo pada %s", today)
        return ReminderRun()
    smap = ledger.settlement_map_by_po()
    subject, body = format_message(rems, today, settlement_map=smap)
    html_body = format_html_message(rems, today, dashboard_url=dashboard_url, settlement_map=smap)
    if not send:
        log.info("DRY-RUN: %d pengingat tidak dikirim", len(rems))
        ConsoleNotifier().send(subject + " [DRY-RUN]", body)
        return ReminderRun(rems)
    if not notifiers:
        log.error("Tidak ada kanal notifikasi aktif; pengingat tidak dikirim.")
        return ReminderRun([], (), ("(tidak ada kanal)",))

    has_real_channels = any(not getattr(n, "is_diagnostic", False) for n in notifiers)
    ok_names: list[str] = []
    ok_real_names: list[str] = []
    failed_names: list[str] = []

    for n in notifiers:
        try:
            _send_compat(n, subject, body, html_body)
            ok_names.append(n.name)
            if not getattr(n, "is_diagnostic", False):
                ok_real_names.append(n.name)
            for r in rems:
                ledger.record_delivery(r.po_id, r.kind, n.name, "sent")
                for old in r.superseded:
                    ledger.record_delivery(r.po_id, old, n.name, "superseded")
            log.info("Pengingat terkirim via %s (%d item)", n.name, len(rems))
        except Exception as e:  # satu kanal gagal tidak boleh menghentikan yang lain
            failed_names.append(n.name)
            for r in rems:
                ledger.record_delivery(r.po_id, r.kind, n.name, "failed", str(e))
            log.error("Kanal %s GAGAL: %s", n.name, e)

    # Jika ada kanal nyata (email/webhook) dan SEMUA kanal nyata gagal (walau console sukses),
    # JANGAN catat di tabel `reminders` agar email/webhook otomatis di-retry pada run berikutnya!
    delivery_ok = ok_real_names if has_real_channels else ok_names
    if not delivery_ok:
        log.error("Semua kanal pengiriman utama gagal; pengingat tidak ditandai selesai dan akan dicoba lagi.")
        return ReminderRun([], tuple(ok_names), tuple(failed_names))

    for r in rems:
        ledger.record_sent(r.po_id, r.kind, ",".join(ok_names))
        for old in r.superseded:
            ledger.record_sent(r.po_id, old, "superseded")
    return ReminderRun(rems, tuple(ok_names), tuple(failed_names))
