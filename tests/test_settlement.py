"""Pengujian migrasi folder output dinamis, template Meroke, dan auto-pelunasan Kertopaten (H-N)."""
from __future__ import annotations

import json
import urllib.request
from datetime import date
from decimal import Decimal
from pathlib import Path
import threading

import docx
import openpyxl
import pytest

from po_reminder.extract import read_docx
from po_reminder.ledger import Ledger
from po_reminder.models import Payment
from po_reminder.po_generator import (
    generate_meroke_xlsx,
    normalize_line_items,
    resolve_output_dir,
)
from po_reminder.settlement import (
    generate_settlement_for_po,
    resolve_settlement_dir,
    run_auto_settlements,
)
from po_reminder.textutil import terbilang_idr
from po_reminder.web_api import create_server, dump_config_toml


def _make_cfg(tmp_path: Path, lead_days: int = 3) -> dict:
    return {
        "timezone": "Asia/Jakarta",
        "db_path": str(tmp_path / "test.db"),
        "report_dir": str(tmp_path / "reports"),
        "log_dir": str(tmp_path / "logs"),
        "inbox": {
            "dirs": [str(tmp_path / "inbox")],
            "ignore": ["pelunasan", "template"],
        },
        "vendors": {
            "kertopaten": {"payment_days": 45, "keywords": ["kertopaten"]},
            "meroke": {"payment_days": 30, "keywords": ["meroke"]},
        },
        "schedule": {
            "holidays": ["2026-12-25", "2027-01-01"],
            "max_per_day": 1,
        },
        "reminders": {"lead_days": [7, 3, 1, 0]},
        "po_generator": {
            "output_dir": str(tmp_path / "generated_po"),
            "meroke_output_dir": str(tmp_path / "PO" / "{year}" / "Meroke" / "Generate"),
            "kertopaten_output_dir": str(tmp_path / "PO" / "{year}" / "Generate"),
            "director_name": "Buddy Setiawan",
            "director_title": "DIREKTUR",
        },
        "settlement": {
            "enabled": True,
            "vendors": ["kertopaten"],
            "lead_days": lead_days,
            "output_dir": str(tmp_path / "PO" / "{year}" / "Generate Pelunasan"),
        },
    }


def _seed_kertopaten_payment(ledger: Ledger, po_id: str, total: str, pickup: date, pay: date) -> Payment:
    p = Payment(
        po_id=po_id,
        vendor="kertopaten",
        total=Decimal(total),
        pickup_date=pickup,
        raw_due=pay,
        pay_date=pay,
        adjustments=[],
        source_file=f"sm-{po_id.split('/')[0]} PO KERTOPATEN.docx",
        status="scheduled",
    )
    ledger.save(p)
    return p


def test_terbilang_idr_matches_real_documents():
    assert terbilang_idr(114_900_000) == "Seratus empat belas juta sembilan ratus ribu rupiah"
    assert terbilang_idr(244_400_000) == "Dua ratus empat puluh empat juta empat ratus ribu rupiah"
    assert terbilang_idr(309_925_000) == "Tiga ratus sembilan juta sembilan ratus dua puluh lima ribu rupiah"
    assert terbilang_idr(212_060_000) == "Dua ratus dua belas juta enam puluh ribu rupiah"
    assert terbilang_idr(1_111) == "Seribu seratus sebelas rupiah"
    assert terbilang_idr(0) == "Nol rupiah"


def test_dynamic_year_output_dirs_and_meroke_template(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    d_mer_2026 = resolve_output_dir(cfg, tmp_path, "meroke", date(2026, 12, 14))
    d_ker_2027 = resolve_output_dir(cfg, tmp_path, "kertopaten", date(2027, 1, 5))
    d_stl_2027 = resolve_settlement_dir(cfg, tmp_path, date(2027, 1, 4))

    assert d_mer_2026 == tmp_path / "PO" / "2026" / "Meroke" / "Generate"
    assert d_ker_2027 == tmp_path / "PO" / "2027" / "Generate"
    assert d_stl_2027 == tmp_path / "PO" / "2027" / "Generate Pelunasan"

    items, _, _ = normalize_line_items([
        {"display_name": "MUTIARA 16.16.16 @ 50 Kg", "qty_input": "5", "unit_input": "ton", "unit_price": "16550"},
        {"display_name": "Vitaflex", "qty_input": "2", "unit_input": "dus", "kg_per_dus": 12, "unit_price": "170000"},
    ])
    out = generate_meroke_xlsx(
        d_mer_2026, items, date(2026, 12, 14), date(2026, 12, 15), "Surya", "D-8401-ED", cfg=cfg
    )
    assert out.exists()
    wb = openpyxl.load_workbook(out, data_only=False)
    try:
        ws = wb.active
        assert pytest.approx(ws.column_dimensions["A"].width, 0.01) == 7.33
        assert pytest.approx(ws.column_dimensions["P"].width, 0.01) == 12.66
        assert pytest.approx(ws.column_dimensions["Q"].width, 0.01) == 16.11
        merged = {str(r) for r in ws.merged_cells.ranges}
        assert {"A1:A2", "B1:Q1", "B2:Q2"}.issubset(merged)
        assert ws["F6"].value == "Kg"
    finally:
        wb.close()


def test_settlement_regular_then_revise_to_fee_keeps_seq_and_replaces_file(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    with Ledger(cfg["db_path"]) as ledger:
        ledger.commit_sequence("kertopaten", 2026, 52)
        _seed_kertopaten_payment(ledger, "46/TM/X/2026", "205675000", date(2026, 11, 2), date(2026, 12, 17))
        ledger.save_po_document({
            "po_id": "46/TM/X/2026", "vendor": "kertopaten", "seq_number": 46,
            "po_date": "2026-10-31", "pickup_date": "2026-11-02",
            "total_weight_kg": "20000", "grand_total": "205675000",
        }, [{
            "display_name": "TAWON 16.16.16 @ 50 Kg", "qty_input": "10", "unit_input": "ton",
            "total_kg": "10000", "unit_price": "15300", "subtotal": "153000000",
        }, {
            "display_name": "KSP @ 50 Kg", "qty_input": "10", "unit_input": "ton",
            "total_kg": "10000", "unit_price": "5267.5", "subtotal": "52675000",
        }])

        # 1. Buat Pelunasan Biasa -> harus dapat sm-53
        s1 = generate_settlement_for_po("46/TM/X/2026", ledger, cfg, tmp_path, mode="regular")
        assert s1["seq_number"] == 53
        assert s1["settlement_no"] == "53/TM/XII/2026"
        assert s1["file_name"] == "sm-53 PELUNASAN PO.46.docx"
        p1 = Path(s1["file_path"])
        assert p1.exists()
        txt1 = read_docx(p1)
        assert "53/TM/XII/2026" in txt1
        assert "TAWON 16.16.16" in txt1
        assert "Dua ratus lima juta enam ratus tujuh puluh lima ribu rupiah" in txt1
        assert "44/TM/X/2026" not in txt1

        # Counter PO berikutnya harus otomatis jadi 54 (shared counter)
        assert ledger.peek_next_sequence("kertopaten", 2026) == 54

        # 2. Revisi ke Pelunasan + Fee (2 bulan) -> seq TETAP 53, file lama terhapus!
        s2 = generate_settlement_for_po(
            "46/TM/X/2026", ledger, cfg, tmp_path,
            mode="with_fee",
            fees=[
                {"label": "Agustus 2026", "amount": "3875000"},
                {"label": "September 2026", "amount": "1800000"},
            ],
        )
        assert s2["seq_number"] == 53
        assert s2["file_name"] == "sm-53 PELUNASAN + Fee PO.46.docx"
        assert s2["fee_total"] == "5675000"
        assert s2["net_transfer"] == "200000000"
        p2 = Path(s2["file_path"])
        assert p2.exists()
        assert not p1.exists()
        txt2 = read_docx(p2)
        assert "Dua ratus juta rupiah" in txt2
        assert "Agustus 2026" in txt2
        assert "September 2026" in txt2
        assert "42/TM/X/2026" not in txt2

        # 3. Validasi Fee >= Total PO harus ditolak
        with pytest.raises(ValueError):
            generate_settlement_for_po(
                "46/TM/X/2026", ledger, cfg, tmp_path,
                mode="with_fee",
                fees=[{"label": "Desember 2026", "amount": "205675000"}],
            )


def test_auto_settlements_custom_lead_days_and_cross_year_reset_01(tmp_path: Path):
    # Custom H-2 (bukan H-3)
    cfg = _make_cfg(tmp_path, lead_days=2)
    with Ledger(cfg["db_path"]) as ledger:
        ledger.commit_sequence("kertopaten", 2026, 52)
        _seed_kertopaten_payment(ledger, "46/TM/X/2026", "205675000", date(2026, 11, 2), date(2026, 12, 17))
        _seed_kertopaten_payment(ledger, "47/TM/XI/2026", "234550000", date(2026, 11, 18), date(2027, 1, 4))

        # Pada 2026-12-14 (H-3), dengan lead_days=2 belum terpicu
        assert run_auto_settlements(ledger, cfg, tmp_path, date(2026, 12, 14)) == []

        # Pada 2026-12-15 (H-2), PO 46 terpicu -> sm-53 di folder 2026
        res = run_auto_settlements(ledger, cfg, tmp_path, date(2026, 12, 15))
        assert len(res) == 1
        assert res[0]["po_id"] == "46/TM/X/2026"
        assert res[0]["seq_number"] == 53

        # Idempoten: jalankan lagi tidak buat duplikat
        assert run_auto_settlements(ledger, cfg, tmp_path, date(2026, 12, 15)) == []

        # Cross-year: PO 47 bayar 2027-01-04 (Senin). H-2 = 2027-01-02 (Sabtu) -> 2027-01-01 (Libur) -> 2026-12-31!
        res_ny = run_auto_settlements(ledger, cfg, tmp_path, date(2026, 12, 31))
        assert len(res_ny) == 1
        assert res_ny[0]["po_id"] == "47/TM/XI/2026"
        assert res_ny[0]["seq_number"] == 1
        assert res_ny[0]["settlement_no"] == "01/TM/I/2027"
        assert res_ny[0]["file_name"] == "sm-01 PELUNASAN PO.47.docx"
        assert "2027" in res_ny[0]["file_path"]


def test_web_api_settings_custom_lead_days_and_reschedule_sync(tmp_path: Path):
    cfg = _make_cfg(tmp_path, lead_days=3)
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(dump_config_toml(cfg), encoding="utf-8")

    server, ctx = create_server(cfg_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def req(method: str, path: str, body: dict | None = None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            r = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=data,
                headers={"Content-Type": "application/json"},
                method=method,
            )
            with opener.open(r, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # 1. Custom lead_days -> H-1 via /api/settings
        req("POST", "/api/settings", {
            "settlement": {
                "enabled": True,
                "lead_days": 1,
                "output_dir": str(tmp_path / "PO" / "{year}" / "Generate Pelunasan"),
                "vendors": ["kertopaten"],
            }
        })
        st_cfg = req("GET", "/api/settings")["settlement"]
        assert st_cfg["lead_days"] == 1

        # 2. Seed PO -> buat pelunasan -> reschedule -> file otomatis update tanggal!
        with ctx.lock:
            _seed_kertopaten_payment(ctx.ledger, "46/TM/X/2026", "205675000", date(2026, 11, 2), date(2026, 12, 17))
        gen = req("POST", "/api/settlements/generate", {"po_id": "46/TM/X/2026", "mode": "regular"})
        seq_orig = gen["settlement"]["seq_number"]

        resc = req("POST", "/api/payments/reschedule", {
            "po_id": "46/TM/X/2026",
            "pay_date": "2026-12-21",
            "reason": "Geser jadwal",
        })
        assert resc["settlement_updated"] is True
        st_after = resc["payment"]["settlement"]
        assert st_after["seq_number"] == seq_orig
        assert st_after["settlement_date"] == "2026-12-21"
        txt = read_docx(Path(st_after["file_path"]))
        assert "21/12/2026" in txt
    finally:
        server.shutdown()
        server.server_close()
        ctx.close()
