import os
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from po_reminder.extract import find_soffice
from po_reminder.ledger import Ledger
from po_reminder.service import collect_files, ingest

requires_soffice = pytest.mark.skipif(not find_soffice(), reason="LibreOffice (soffice) tidak terpasang")

FIX = Path(__file__).parent / "fixtures"


def make_old(path: Path, days: int) -> None:
    ts = (datetime.now() - timedelta(days=days)).timestamp()
    os.utime(path, (ts, ts))


def cfg_for(src: Path, **inbox) -> dict:
    return {
        "inbox": {"dirs": [str(src)], **inbox},
        "vendors": {
            "kertopaten": {"payment_days": 45, "keywords": ["kertopaten"]},
            "meroke": {"payment_days": 30, "keywords": ["meroke"]},
        },
        "schedule": {"holidays": [], "max_per_day": 1},
    }


def test_collect_files_dedupes_and_ignores(tmp_path):
    root = tmp_path / "po"
    sub = root / "Meroke"
    sub.mkdir(parents=True)
    (root / "sm-46 PO KERTOPATEN.doc").write_bytes(b"x")
    (root / "sm-47 PELUNASAN PO. 12.doc").write_bytes(b"x")
    (root / "Template.doc").write_bytes(b"x")
    (root / "hitung tawon.xlsx").write_bytes(b"x")
    (sub / "PO MEROKE.xlsx").write_bytes(b"x")

    files = collect_files([root, sub], ignore=["pelunasan", "template", "hitung tawon"])
    names = sorted(f.name for f in files)
    # Meroke ditemukan dari induk dan subfolder, tetapi hanya dikembalikan sekali.
    assert names == ["PO MEROKE.xlsx", "sm-46 PO KERTOPATEN.doc"]


def test_max_age_only_applies_to_folder_scan(tmp_path):
    d = tmp_path / "po"
    d.mkdir()
    (d / "new.xlsx").write_bytes(b"x")
    old = d / "old.xlsx"
    old.write_bytes(b"x")
    make_old(old, 90)

    assert [f.name for f in collect_files([d], max_age_days=60)] == ["new.xlsx"]
    assert [f.name for f in collect_files([old], max_age_days=60)] == ["old.xlsx"]
    assert len(collect_files([d], max_age_days=0)) == 2


@requires_soffice
def test_ingest_uses_config_dirs_and_ignores_pelunasan(tmp_path):
    src = tmp_path / "po"
    src.mkdir()
    shutil.copy(FIX / "sm-46_PO_KERTOPATEN.doc", src / "sm-46 PO KERTOPATEN.doc")
    (src / "sm-99 PELUNASAN PO. 1.doc").write_bytes(b"bukan dokumen")

    res = ingest([], Ledger(tmp_path / "t.db"), cfg_for(src, ignore=["pelunasan"],
                                                        max_age_days=60),
                 today=date(2026, 11, 12))
    assert [p.po_id for p in res.scheduled] == ["46/TM/X/2026"]
    assert res.failed == []


@requires_soffice
def test_old_files_skipped_unless_include_old(tmp_path):
    src = tmp_path / "po"
    src.mkdir()
    f = src / "sm-46 PO KERTOPATEN.doc"
    shutil.copy(FIX / "sm-46_PO_KERTOPATEN.doc", f)
    make_old(f, 200)

    cfg = cfg_for(src, max_age_days=60)
    led = Ledger(tmp_path / "t.db")
    assert ingest([], led, cfg, today=date(2026, 11, 12)).scheduled == []
    res = ingest([], led, cfg, today=date(2026, 11, 12), include_old=True)
    assert [p.po_id for p in res.scheduled] == ["46/TM/X/2026"]
