"""CLI:  python -m po_reminder <perintah>

  web              jalankan Web Dashboard & Workbench lokal (http://127.0.0.1:8000)
  ingest PATH...   baca PO (file/folder), validasi, jadwalkan, simpan, buat laporan
  remind           kirim pengingat yang jatuh tempo hari ini (jalankan harian via cron)
  list             tampilkan jadwal (--status scheduled|paid|all)
  report           buat ulang CSV/XLSX multi-sheet
  mark-paid PO_ID  tandai lunas (menghentikan pengingat)
  mark-unpaid ID   batalkan status lunas & reset riwayat pengingat
  cancel PO_ID     hapus PO dari jadwal
  reset-schedule   hapus semua jadwal belum lunas (setelah config berubah)
  backup           backup database SQLite secara atomik
  test-notifier    kirim pesan uji ke semua kanal notifikasi aktif
  convert DIR      konversi batch .doc/.xlsx -> docx/pdf (opsional)
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .extract import soffice_convert
from .ledger import Ledger
from .models import ExtractionError
from .reminders import build_notifiers, run_reminders
from .report import console_table, write_reports
from .service import archive_files, collect_files, holidays_from, ingest, load_config
from .settlement import generate_settlement_for_po, run_auto_settlements


def load_dotenv(path: str | Path = ".env") -> None:
    """Muat .env tanpa dependency; jangan menimpa environment yang sudah ada."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def setup_logging(log_dir: str, verbose: bool) -> None:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(Path(log_dir) / "po_reminder.log", maxBytes=2_000_000,
                                              backupCount=5, encoding="utf-8")
    sh = logging.StreamHandler(sys.stderr)
    for h in (fh, sh):
        h.setFormatter(fmt)
        root.addHandler(h)


def load_timezone(name: str):
    """ZoneInfo butuh paket `tzdata` di Windows; jika tidak ada, pakai zona waktu lokal."""
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        tz = datetime.now().astimezone().tzinfo
        logging.getLogger(__name__).warning(
            "Zona waktu %s tidak tersedia (pasang paket tzdata); memakai zona waktu lokal %s", name, tz)
        return tz


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="po_reminder", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("web", help="jalankan Web Dashboard & Workbench lokal")
    s.add_argument("--host", default=None, help="alamat bind (default dari config atau 127.0.0.1)")
    s.add_argument("--port", type=int, default=None, help="port server (default dari config atau 8000)")

    s = sub.add_parser("ingest")
    s.add_argument("paths", nargs="*", help="file/folder; kosong = pakai [inbox] dirs di config")
    s.add_argument("--archive", nargs="?", const="arsip", default=None,
                   help="pindahkan file yang berhasil diproses ke folder arsip (default: arsip). "
                        "Hanya file di dalam folder proyek yang dipindah.")
    s.add_argument("--all", action="store_true",
                   help="abaikan batas [inbox] max_age_days (proses semua file)")
    s = sub.add_parser("remind")
    s.add_argument("--today", help="YYYY-MM-DD (untuk simulasi)")
    s.add_argument("--send", action="store_true", help="kirim sungguhan (tanpa ini = dry-run)")
    s = sub.add_parser("generate-settlements", help="buat otomatis surat pelunasan Kertopaten (H-N)")
    s.add_argument("--today", help="YYYY-MM-DD (untuk simulasi)")
    s.add_argument("--po", default=None, help="buat untuk 1 nomor PO tertentu")
    s.add_argument("--dry-run", action="store_true", help="simulasi tanpa menulis file")
    s = sub.add_parser("list")
    s.add_argument("--status", choices=["all", "scheduled", "paid"], default="all")
    sub.add_parser("report")
    s = sub.add_parser("mark-paid")
    s.add_argument("po_id")
    s.add_argument("--ref", default=None, help="nomor referensi transfer")
    s.add_argument("--method", default=None, help="metode/bank pembayaran")
    s.add_argument("--notes", default=None, help="catatan pelunasan")
    s = sub.add_parser("mark-unpaid"); s.add_argument("po_id")
    s = sub.add_parser("cancel"); s.add_argument("po_id")
    s = sub.add_parser("reset-schedule"); s.add_argument("--yes", action="store_true")
    s = sub.add_parser("backup", help="backup database SQLite secara atomik")
    s.add_argument("--out", default="backups", help="folder tujuan backup (default: backups)")
    sub.add_parser("test-notifier")
    s = sub.add_parser("convert"); s.add_argument("dir"); s.add_argument("--to", choices=["docx", "pdf"], default="docx")
    s.add_argument("--out", default="converted")
    a = ap.parse_args(argv)

    cfg_path = Path(a.config).resolve()
    load_dotenv(cfg_path.parent / ".env")
    load_dotenv()  # fallback CWD
    cfg = load_config(cfg_path)
    setup_logging(cfg.get("log_dir", "logs"), a.verbose)
    tz = load_timezone(cfg.get("timezone", "Asia/Jakarta"))
    today = date.fromisoformat(getattr(a, "today", None)) if getattr(a, "today", None) else datetime.now(tz).date()

    if a.cmd == "web":
        from .web_api import run_server
        web_cfg = cfg.get("web", {})
        host = a.host or web_cfg.get("host", "127.0.0.1")
        port = a.port or int(web_cfg.get("port", 8000))
        run_server(cfg_path, host=host, port=port)
        return 0

    with Ledger(cfg.get("db_path", "data/po_reminder.db")) as ledger:
        if a.cmd == "ingest":
            res = ingest(a.paths, ledger, cfg, today=today, include_old=a.all)
            if res.scheduled:
                print(console_table(res.scheduled))
            for name in res.unchanged:
                print(f"= tidak berubah: {name}")
            for name, w in res.warnings:
                print(f"! PERINGATAN {name}: {w}")
            for name, err in res.failed:
                print(f"X GAGAL {name}: {err}", file=sys.stderr)
            if a.archive:
                root = cfg_path.parent
                local = [f for f in res.processed_files if Path(f).resolve().is_relative_to(root)]
                moved = archive_files(local, a.archive)
                print(f"Diarsipkan: {len(moved)} file -> {a.archive}")
            csv_p, xlsx_p = write_reports(ledger.all(), cfg.get("report_dir", "reports"), today)
            dibuat = "  |  ".join(str(p) for p in (csv_p, xlsx_p) if p)
            print(f"\nLaporan: {dibuat or '(gagal ditulis - file laporan sedang dibuka?)'}")
            return 1 if res.failed else 0
        if a.cmd == "remind":
            dash_url = cfg.get("web", {}).get("dashboard_url", "")
            run = run_reminders(ledger, build_notifiers(cfg), today, cfg["reminders"]["lead_days"],
                                holidays_from(cfg), send=a.send, dashboard_url=dash_url)
            if run.failed_channels:
                print(f"X GAGAL mengirim via: {', '.join(run.failed_channels)}", file=sys.stderr)
                return 1
            if not run:
                print("Tidak ada pengingat yang jatuh tempo.")
            return 0
        if a.cmd == "generate-settlements":
            root = cfg_path.parent
            if a.po:
                saved = generate_settlement_for_po(
                    a.po, ledger, cfg, root, mode="regular", trigger_source="cli", actor="cli"
                )
                print(f"OK  {saved['po_id']} -> {saved['file_path']}")
                return 0
            items = run_auto_settlements(ledger, cfg, root, today, dry_run=a.dry_run)
            if not items:
                print("Tidak ada surat pelunasan baru yang jatuh tempo dibuat hari ini.")
            for it in items:
                if a.dry_run:
                    print(f"[DRY-RUN] {it['po_id']} | bayar {it['pay_date']} | trigger {it['trigger_date']}")
                else:
                    print(f"OK  {it['po_id']} -> {it['file_path']}")
            return 0
        if a.cmd == "list":
            status = None if a.status == "all" else a.status
            print(console_table(ledger.all(status)))
            return 0
        if a.cmd == "report":
            for p in write_reports(ledger.all(), cfg.get("report_dir", "reports"), today):
                if p:
                    print(p)
            return 0
        if a.cmd == "mark-paid":
            ok = ledger.mark_paid(a.po_id, payment_ref=a.ref, payment_method=a.method, notes=a.notes, actor="cli")
            print("OK" if ok else f"PO {a.po_id} tidak ditemukan")
            return 0 if ok else 1
        if a.cmd == "mark-unpaid":
            ok = ledger.mark_unpaid(a.po_id, actor="cli")
            print("OK" if ok else f"PO {a.po_id} tidak ditemukan")
            return 0 if ok else 1
        if a.cmd == "cancel":
            ex = ledger.get(a.po_id)
            ledger.delete(a.po_id, actor="cli")
            print("OK" if ex else f"PO {a.po_id} tidak ditemukan")
            return 0 if ex else 1
        if a.cmd == "reset-schedule":
            if not a.yes:
                print("Gunakan --yes untuk menghapus semua jadwal yang belum lunas.", file=sys.stderr)
                return 1
            n = ledger.reset_scheduled(actor="cli")
            print(f"{n} jadwal dihapus. Jalankan ingest untuk menjadwalkan ulang.")
            return 0
        if a.cmd == "backup":
            ts = datetime.now(tz).strftime("%Y%m%d_%H%M%S")
            dest = Path(a.out) / f"po_reminder_{ts}.db"
            ledger.backup(dest)
            print(f"Backup tersimpan: {dest}")
            return 0
        if a.cmd == "test-notifier":
            notifiers = build_notifiers(cfg)
            if not notifiers:
                print("Tidak ada kanal notifikasi aktif.", file=sys.stderr)
                return 1
            failed = 0
            for n in notifiers:
                try:
                    n.send("[PO] Tes notifikasi", f"Tes dari sistem pengingat PO pada {today}.")
                    print(f"OK   {n.name}")
                except Exception as e:
                    failed += 1
                    print(f"GAGAL {n.name}: {e}", file=sys.stderr)
            return 1 if failed else 0
        if a.cmd == "convert":
            fails = 0
            for f in collect_files([a.dir]):
                if f.suffix.lower() == (".pdf" if a.to == "pdf" else ".docx"):
                    continue
                try:
                    print("OK ", soffice_convert(f, a.to, Path(a.out)))
                except ExtractionError as e:
                    fails += 1
                    print("GAGAL", e, file=sys.stderr)
            return 1 if fails else 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
