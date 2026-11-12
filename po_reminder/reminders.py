"""Sistem pengingat: menentukan pengingat yang jatuh tempo + pengiriman multi-kanal."""
from __future__ import annotations

import json
import logging
import os
import smtplib
import ssl
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta
from email.message import EmailMessage

from .ledger import Ledger
from .scheduler import previous_business_day
from .textutil import DAY_NAMES_ID

log = logging.getLogger(__name__)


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
        # Beberapa lead bisa jatuh di hari yang sama (mis. T-3 dan T-1 untuk pembayaran
        # Senin sama-sama jatuh Jumat). Pilih lead paling awal yang jatuh hari ini agar
        # pengingat "3 hari sebelumnya" tetap terkirim; lead yang lebih dekat ditandai
        # superseded. Saat job telat, fallback ke lead paling mendesak.
        today_leads = [l for l in eligible if trigger_date(p.pay_date, l, holidays) == today]
        urgent = max(today_leads) if today_leads else min(eligible)
        kind = f"T-{urgent}"
        if kind in sent:
            continue
        older = tuple(f"T-{l}" for l in eligible if l != urgent and f"T-{l}" not in sent)
        out.append(Reminder(p.po_id, p.vendor, p.total, p.pay_date, kind, left, older))
    return sorted(out, key=lambda r: (r.pay_date, r.po_id))


def format_message(rems: list[Reminder], today: date) -> tuple[str, str]:
    overdue = sum(r.days_left < 0 for r in rems)
    subject = f"[PO] {len(rems)} pengingat pembayaran" + (f" ({overdue} TERLAMBAT)" if overdue else "")
    lines = [f"Pengingat pembayaran PO - {DAY_NAMES_ID[today.weekday()]}, {today.isoformat()}", ""]
    for r in rems:
        if r.days_left < 0:
            when = f"TERLAMBAT {-r.days_left} hari"
        elif r.days_left == 0:
            when = "HARI INI"
        else:
            when = f"{r.days_left} hari lagi"
        lines.append(f"- {r.vendor.upper()} | PO {r.po_id} | Rp {r.total:,.0f} | bayar "
                     f"{DAY_NAMES_ID[r.pay_date.weekday()]} {r.pay_date.isoformat()} ({when})")
    return subject, "\n".join(lines)


# ----------------------------------------------------------------------------- kanal notifikasi
class Notifier:
    name = "base"

    def send(self, subject: str, body: str) -> None:
        raise NotImplementedError


class ConsoleNotifier(Notifier):
    name = "console"

    def send(self, subject, body):
        print(f"\n=== {subject} ===\n{body}\n")


def _env(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name!r} belum diisi") from None


class EmailNotifier(Notifier):
    name = "email"

    def __init__(self, cfg):
        self.cfg = cfg

    def send(self, subject, body):
        c = self.cfg
        # Resolve kredensial SEBELUM koneksi agar salah konfigurasi gagal cepat.
        user, password = _env(c["user_env"]), _env(c["password_env"])
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, c["from"], ", ".join(c["to"])
        msg.set_content(body)
        with smtplib.SMTP_SSL(c["smtp_host"], c.get("smtp_port", 465), context=ssl.create_default_context(),
                              timeout=30) as s:
            s.login(user, password)
            s.send_message(msg)


class WebhookNotifier(Notifier):
    name = "webhook"

    def __init__(self, cfg):
        self.cfg = cfg

    def send(self, subject, body):
        payload = dict(self.cfg.get("extra", {}))
        payload[self.cfg.get("text_field", "text")] = f"{subject}\n\n{body}"
        req = urllib.request.Request(_env(self.cfg["url_env"]), json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"})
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


def run_reminders(ledger: Ledger, notifiers: list[Notifier], today: date, lead_days: list[int],
                  holidays=frozenset(), send: bool = True) -> ReminderRun:
    """send=False -> dry-run: hanya tampilkan, tidak dikirim & tidak dicatat."""
    rems = collect_due(ledger, today, lead_days, holidays)
    if not rems:
        log.info("Tidak ada pengingat yang jatuh tempo pada %s", today)
        return ReminderRun()
    subject, body = format_message(rems, today)
    if not send:
        log.info("DRY-RUN: %d pengingat tidak dikirim", len(rems))
        ConsoleNotifier().send(subject + " [DRY-RUN]", body)
        return ReminderRun(rems)
    if not notifiers:
        log.error("Tidak ada kanal notifikasi aktif; pengingat tidak dikirim.")
        return ReminderRun([], (), ("(tidak ada kanal)",))
    ok, failed = [], []
    for n in notifiers:
        try:
            n.send(subject, body)
            ok.append(n.name)
            log.info("Pengingat terkirim via %s (%d item)", n.name, len(rems))
        except Exception as e:  # satu kanal gagal tidak boleh menghentikan yang lain
            failed.append(n.name)
            log.error("Kanal %s GAGAL: %s", n.name, e)
    if not ok:
        log.error("Semua kanal gagal; pengingat tidak dicatat dan akan dicoba lagi pada run berikutnya.")
        return ReminderRun([], (), tuple(failed))
    for r in rems:   # dicatat hanya jika >=1 kanal berhasil
        ledger.record_sent(r.po_id, r.kind, ",".join(ok))
        for old in r.superseded:
            ledger.record_sent(r.po_id, old, "superseded")
    return ReminderRun(rems, tuple(ok), tuple(failed))
