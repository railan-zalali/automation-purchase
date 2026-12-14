"""Orkestrasi: baca file -> validasi -> jadwalkan -> simpan ke ledger."""
from __future__ import annotations

import logging
import os
import shutil
import tomllib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .extract import SUPPORTED, extract_po, read_text
from .ledger import Ledger
from .models import ExtractionError, Payment, PurchaseOrder
from .scheduler import compute_raw_due, schedule

log = logging.getLogger(__name__)
DEFAULT_IGNORE_DIRS = ("arsip", ".git", "__pycache__", ".venv", "converted", "generate pelunasan")


def load_config(path: str | Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def holidays_from(cfg: dict) -> frozenset[date]:
    return frozenset(date.fromisoformat(d) for d in cfg.get("schedule", {}).get("holidays", []))


def collect_files(paths: list[str | Path], ignore: tuple[str, ...] | list[str] = (),
                  max_age_days: int = 0, today: date | None = None,
                  ignore_dirs: tuple[str, ...] | list[str] = DEFAULT_IGNORE_DIRS) -> list[Path]:
    """Kumpulkan file PO dari beberapa folder.

    - Folder dipindai rekursif; file yang ditemukan dua kali (mis. induk + subfolder)
      hanya diproses sekali.
    - `ignore` = kata pada nama file yang membuat file dilewati (case-insensitive),
      mis. "pelunasan".
    - `ignore_dirs` = nama subfolder yang dilewati (mis. "arsip").
    - `max_age_days` = hanya file yang diubah dalam N hari terakhir. Hanya berlaku untuk
      hasil pemindaian folder; file yang disebut eksplisit selalu diproses.
    """
    keys = tuple(k.lower() for k in ignore if k)
    skip_dirs = {d.lower() for d in ignore_dirs if d}
    cutoff = (today or date.today()) - timedelta(days=max_age_days) if max_age_days > 0 else None
    out: dict[str, Path] = {}
    for p in map(Path, paths):
        if not p.exists():
            log.warning("Folder/file inbox tidak ditemukan (dilewati): %s", p)
            continue
        explicit = p.is_file()
        candidates = [p] if explicit else sorted(p.rglob("*"))
        for f in candidates:
            if not f.is_file() or f.suffix.lower() not in SUPPORTED:
                continue
            if not explicit:
                rel_parts = [part.lower() for part in f.relative_to(p).parts[:-1]]
                if any(part in skip_dirs for part in rel_parts):
                    continue
            name = f.name
            if name.startswith(("~$", ".")) or any(k in name.lower() for k in keys):
                continue
            if cutoff and not explicit and date.fromtimestamp(f.stat().st_mtime) < cutoff:
                continue
            out.setdefault(os.path.normcase(str(f.resolve())), f)
    return list(out.values())


@dataclass
class IngestResult:
    scheduled: list[Payment] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[tuple[str, str]] = field(default_factory=list)
    processed_files: list[Path] = field(default_factory=list)


def _safe_preview_text(path: Path) -> str:
    try:
        return read_text(path)[:4000]
    except Exception:
        return ""


def ingest(paths, ledger: Ledger, cfg: dict, today: date | None = None,
           include_old: bool = False, queue_failures: bool = True) -> IngestResult:
    res = IngestResult()
    today = today or date.today()
    vendors = cfg["vendors"]
    days = {v: c["payment_days"] for v, c in vendors.items()}
    batch: dict[str, PurchaseOrder] = {}
    file_for_po: dict[str, Path] = {}

    inbox = cfg.get("inbox", {})
    paths = list(paths) or list(inbox.get("dirs", ["inbox"]))
    ignore = inbox.get("ignore", [])
    ignore_dirs = inbox.get("ignore_dirs", DEFAULT_IGNORE_DIRS)
    max_age_days = 0 if include_old else int(inbox.get("max_age_days", 0))

    for f in collect_files(paths, ignore, max_age_days, today, ignore_dirs=ignore_dirs):
        if ledger.is_generated_file(f.name, str(f.resolve())):
            res.unchanged.append(f"{f.name} (dibuat via Photo-to-PO)")
            res.processed_files.append(f)
            continue
        try:
            po = extract_po(f, vendors)
        except ExtractionError as e:
            log.error("GAGAL %s: %s", f.name, e)
            res.failed.append((f.name, str(e)))
            if queue_failures:
                ledger.add_review_item(f.name, str(f), _safe_preview_text(f), str(e))
            continue
        except Exception as e:  # file rusak / terkunci, dsb.
            log.exception("Error tak terduga membaca %s", f.name)
            err = f"{type(e).__name__}: {e}"
            res.failed.append((f.name, err))
            if queue_failures:
                ledger.add_review_item(f.name, str(f), "", err)
            continue
        for w in po.warnings:
            log.warning("%s: %s", f.name, w)
            res.warnings.append((f.name, w))
        if po.po_id in batch:
            old = batch[po.po_id]
            if (old.total, old.pickup_date) != (po.total, po.pickup_date):
                err = f"No. PO {po.po_id} ganda dengan data berbeda ({old.source_file})."
                res.failed.append((f.name, err))
                if queue_failures:
                    ledger.add_review_item(f.name, str(f), _safe_preview_text(f), err, {
                        "po_id": po.po_id, "vendor": po.vendor,
                        "total": str(po.total), "pickup_date": po.pickup_date.isoformat(),
                    })
            else:
                res.unchanged.append(f"{f.name} (duplikat {old.source_file})")
                res.processed_files.append(f)
            continue
        batch[po.po_id] = po
        file_for_po[po.po_id] = f

    to_schedule: list[PurchaseOrder] = []
    replacing_ids: set[str] = set()
    for po in batch.values():
        ex = ledger.get(po.po_id)
        if ex is None:
            to_schedule.append(po)
        elif (ex.total, ex.pickup_date) == (po.total, po.pickup_date):
            res.unchanged.append(po.po_id)
            res.processed_files.append(file_for_po[po.po_id])
            expected_raw = compute_raw_due(po.pickup_date, days[po.vendor])
            if ex.status == "scheduled" and ex.raw_due != expected_raw:
                res.warnings.append((po.source_file,
                                     f"Termin {po.vendor} berubah (tersimpan {ex.raw_due}, "
                                     f"seharusnya {expected_raw}); jalankan reset-schedule lalu ingest ulang."))
        elif ex.status == "paid":
            err = f"PO {po.po_id} sudah LUNAS tetapi data berubah; periksa manual."
            res.failed.append((po.source_file, err))
            if queue_failures:
                ledger.add_review_item(po.source_file, str(file_for_po[po.po_id]),
                                       _safe_preview_text(file_for_po[po.po_id]), err, {
                                           "po_id": po.po_id, "vendor": po.vendor,
                                           "total": str(po.total), "pickup_date": po.pickup_date.isoformat(),
                                       })
        else:
            log.warning("PO %s berubah (total/tgl ambil); dijadwalkan ulang & pengingat direset.", po.po_id)
            replacing_ids.add(po.po_id)
            to_schedule.append(po)

    max_per_day = int(cfg.get("schedule", {}).get("max_per_day", 1))
    # Exclude PO yang sedang dijadwalkan ulang agar slot lamanya dibebaskan tanpa delete sebelum save!
    occupied = ledger.occupied_dates(exclude_po=replacing_ids)
    payments = schedule(to_schedule, days, holidays_from(cfg), occupied,
                        max_per_day=max_per_day)
    for p in payments:
        try:
            if p.po_id in replacing_ids:
                ledger.replace_payment_atomic(p)
            else:
                ledger.save(p)
                ledger.log_audit(p.po_id, "scheduled", "ingest", {
                    "vendor": p.vendor, "total": str(p.total), "pay_date": p.pay_date.isoformat(),
                })
        except Exception as e:
            log.exception("Gagal menyimpan jadwal %s", p.po_id)
            res.failed.append((p.source_file, f"Gagal menyimpan jadwal {p.po_id}: {e}"))
            continue
        log.info("JADWAL %s %s: ambil %s -> tenggat %s -> bayar %s %s", p.vendor, p.po_id, p.pickup_date,
                 p.raw_due, p.pay_date, f"[{'; '.join(p.adjustments)}]" if p.adjustments else "")
        res.scheduled.append(p)
        res.processed_files.append(file_for_po[p.po_id])
        if p.pay_date < today:
            w = (f"PO {p.po_id} sudah melewati tanggal bayar ({p.pay_date}); "
                 f"pengingat akan langsung berstatus TERLAMBAT.")
            log.warning("%s: %s", p.source_file, w)
            res.warnings.append((p.source_file, w))
    return res


def archive_files(files: list[Path], dest: str | Path) -> list[Path]:
    """Pindahkan file yang sudah diproses ke folder arsip agar tidak di-parse tiap hari."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    moved = []
    for f in files:
        target = dest / f.name
        i = 1
        while target.exists():
            target = dest / f"{f.stem}_{i}{f.suffix}"
            i += 1
        shutil.move(str(f), str(target))
        moved.append(target)
    return moved
