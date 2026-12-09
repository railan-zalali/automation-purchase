"""Unit & integration tests untuk modul Photo-to-PO v3.0 (Catalog, Generator, Sequence, Web API)."""
from __future__ import annotations

import base64
import json
import threading
import urllib.request
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl

from po_reminder.catalog import parse_and_match_text, seed_default_catalog
from po_reminder.extract import extract_po
from po_reminder.ledger import Ledger
from po_reminder.po_generator import (
    format_kertopaten_po_id,
    generate_kertopaten_docx,
    generate_meroke_xlsx,
    normalize_line_items,
)
from po_reminder.web_api import create_server

VENDORS = {
    "kertopaten": {"payment_days": 45, "keywords": ["kertopaten"]},
    "meroke": {"payment_days": 30, "keywords": ["meroke"]},
}


def test_catalog_seeding_and_anomaly_cleanup():
    with Ledger(":memory:") as ledger:
        count = seed_default_catalog(ledger)
        assert count == 101  # 42 Kertopaten + 59 Meroke (setelah deduplikasi CSV)
        prods = ledger.list_products()
        assert sum(1 for p in prods if p["vendor"] == "kertopaten") == 42
        assert sum(1 for p in prods if p["vendor"] == "meroke") == 59

        # Provit Vitai dari CSV sudah dikoreksi menjadi Provit Maxi (12 kg/dus, Rp 42.000)
        maxi = [p for p in prods if p["catalog_name"] == "Provit Maxi"]
        assert len(maxi) == 1
        assert maxi[0]["price_per_kg"] == "42000"
        assert maxi[0]["kg_per_dus"] == 12.0

        # Semua item Kertopaten memiliki default 20 kg/dus, dan semua kemasan @ 1 Kg default unit_mode='dus'
        kerto = [p for p in prods if p["vendor"] == "kertopaten"]
        assert all(p["kg_per_dus"] == 20.0 for p in kerto)
        tawon_1kg = [p for p in kerto if p["catalog_name"] == "NPK16BIRU-1"][0]
        assert tawon_1kg["unit_mode"] == "dus"
        mutiara_1kg = [p for p in prods if p["vendor"] == "meroke" and p["po_display_name"] == "MUTIARA 16.16.16 @ 1 Kg"][0]
        assert mutiara_1kg["unit_mode"] == "dus"
        assert mutiara_1kg["kg_per_dus"] == 24.0


def test_fuzzy_matching_meroke_and_kertopaten_samples():
    with Ledger(":memory:") as ledger:
        seed_default_catalog(ledger)
        prods = ledger.list_products()

        # Sampel foto Meroke (termasuk orphan lines & typo OCR)
        meroke_raw = (
            "Urower 25kg 3.c0oky\n"
            "kalinitra @lkg 25 dus\n"
            "= 30 dus\n"
            "Provit maxi\n"
            "muriara 16.1616. Sokg = 12.000\n"
            "5 dus\n"
            "Vifaflex\n"
            "= 10 des\n"
            "FE - EOTA\n"
        )
        m = parse_and_match_text(meroke_raw, prods)
        assert m["vendor"] == "meroke"
        assert len(m["items"]) == 6
        _, m_kg, m_tot = normalize_line_items(m["items"])
        assert m_kg == Decimal("16140")
        assert m_tot == Decimal("312870000")

        # Sampel foto Kertopaten (termasuk context carry-over Tawon 16 -> Tawon @ 5kg & gudang Cibitung)
        kerto_raw = (
            "Tawon 16. @ 1kg = 5000\n"
            "Tawon @ 5kg = 10.000\n"
            "Kamagsul @ 1kg = 25 dus\n"
            "Ksp @ 50kg = 10.000\n"
        )
        k = parse_and_match_text(kerto_raw, prods, warehouse_hint="CIBITUNG")
        assert k["vendor"] == "kertopaten"
        assert len(k["items"]) == 4
        assert k["items"][1]["display_name"] == "TAWON 16.16.16 @ 5 Kg"
        assert k["items"][2]["total_kg"] == "500"  # 25 dus * 20 kg
        assert k["items"][3]["unit_price"] == "3650"  # Harga Jakarta / Cibitung
        _, k_kg, k_tot = normalize_line_items(k["items"])
        assert k_kg == Decimal("25500")
        assert k_tot == Decimal("296500000")

        # Cek ganti gudang ke SURABAYA -> harga KSP Rp 3.500
        ksby = parse_and_match_text("Ksp @ 50kg = 10.000", prods, vendor_hint="kertopaten", warehouse_hint="SURABAYA")
        assert ksby["items"][0]["unit_price"] == "3500"


def test_generators_and_kertopaten_roundtrip_extract(tmp_path: Path):
    with Ledger(":memory:") as ledger:
        seed_default_catalog(ledger)
        prods = ledger.list_products()

        # 1. Meroke XLSX
        m = parse_and_match_text("Grower 25kg = 3.000kg\nVitaflex = 5 dus\n", prods)
        m_items, _, _ = normalize_line_items(m["items"])
        xlsx_p = generate_meroke_xlsx(
            tmp_path, m_items, date(2026, 12, 9), date(2026, 12, 10), "Surya", "D-8401-ED"
        )
        assert xlsx_p.name == "PO MEROKE TGL 9 Desember 2026.xlsx"
        wb = openpyxl.load_workbook(xlsx_p, data_only=False)
        ws = wb.active
        assert ws["F6"].value == "Kg"  # Sesuai konfirmasi user: label total berat = Kg
        assert ws["Q4"].value == "=A4*1000*L4"
        assert ws["E5"].value == "=A5*12"
        assert ws["Q6"].value == "=SUM(Q4:Q5)"
        wb.close()

        # 2. Kertopaten DOCX + Round-trip dengan extract_po()
        k = parse_and_match_text(
            "Tawon 16. @ 1kg = 5000\nTawon @ 5kg = 10.000\nKamagsul @ 1kg = 25 dus\nKsp @ 50kg = 10.000",
            prods, warehouse_hint="CIBITUNG",
        )
        k_items, k_kg, k_tot = normalize_line_items(k["items"])
        po_id = format_kertopaten_po_id(50, date(2026, 12, 9))
        docx_p = generate_kertopaten_docx(
            tmp_path, po_id, 50, k_items, k_kg, k_tot,
            date(2026, 12, 9), date(2026, 12, 10), "Surya", "D-8401-ED",
        )
        assert docx_p.name == "sm-50 PO KERTOPATEN.docx"
        extracted = extract_po(docx_p, VENDORS)
        assert extracted.po_id == "50/TM/XII/2026"
        assert extracted.vendor == "kertopaten"
        assert extracted.total == Decimal("296500000")
        assert extracted.pickup_date == date(2026, 12, 10)
        assert extracted.warnings == ()


def test_annual_sequence_reset():
    with Ledger(":memory:") as ledger:
        assert ledger.peek_next_sequence("kertopaten", 2026) == 1
        ledger.commit_sequence("kertopaten", 2026, 49)
        assert ledger.peek_next_sequence("kertopaten", 2026) == 50
        # Tahun baru otomatis reset ke 1
        assert ledger.peek_next_sequence("kertopaten", 2027) == 1
        assert format_kertopaten_po_id(1, date(2027, 1, 4)) == "01/TM/I/2027"


def test_web_api_generate_photo_po_end_to_end(tmp_path: Path):
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'timezone = "Asia/Jakarta"\n'
        'db_path = "data/test.db"\n'
        'report_dir = "reports"\n'
        'attachment_dir = "data/attachments"\n'
        '[inbox]\ndirs = ["inbox"]\n'
        '[vendors.kertopaten]\npayment_days = 45\nkeywords = ["kertopaten"]\n'
        '[vendors.meroke]\npayment_days = 30\nkeywords = ["meroke"]\n'
        '[schedule]\nholidays = ["2026-12-25", "2027-01-01"]\nmax_per_day = 1\n'
        '[reminders]\nlead_days = [7, 3, 1, 0]\n'
        '[notifiers.console]\nenabled = true\n'
        '[po_generator]\noutput_dir = "generated_po"\nocr_engine = "rapidocr_local"\n',
        encoding="utf-8",
    )
    server, ctx = create_server(cfg_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def req_json(path: str, data: dict | None = None):
            r = urllib.request.Request(
                base + path,
                data=json.dumps(data).encode("utf-8") if data is not None else None,
                headers={"Content-Type": "application/json"} if data is not None else {},
                method="POST" if data is not None else "GET",
            )
            with opener.open(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        # 1. Meta & Catalog ter-seed otomatis
        st, meta = req_json("/api/po-photo/meta")
        assert st == 200
        assert len(meta["products"]) == 101

        # 2. Preview jadwal bayar
        st, prev = req_json("/api/po-photo/preview-schedule", {
            "vendor": "kertopaten",
            "pickup_date": "2026-12-10",
            "po_id": "50/TM/XII/2026",
        })
        assert st == 200
        assert prev["payment_days"] == 45

        # 3. Generate PO Kertopaten + lampiran foto dummy + cek otomatis masuk Ledger
        dummy_jpg = base64.b64encode(b"\xff\xd8\xff\xe0dummyjpeg").decode("ascii")
        st, gen = req_json("/api/po-documents/generate", {
            "vendor": "kertopaten",
            "po_id": "50/TM/XII/2026",
            "po_date": "2026-12-09",
            "pickup_date": "2026-12-10",
            "driver_name": "Surya",
            "vehicle_no": "D-8401-ED",
            "warehouse": "CIBITUNG",
            "transport_mode": "SENDIRI",
            "source_photo_b64": dummy_jpg,
            "source_photo_name": "Po_Kertopaten.jpeg",
            "items": [
                {"display_name": "TAWON 16.16.16 @ 1 Kg", "qty_input": "5", "unit_input": "ton", "kg_per_dus": 0, "unit_price": "16800"},
                {"display_name": "Kamagsul @ 1 Kg", "qty_input": "25", "unit_input": "dus", "kg_per_dus": 20, "unit_price": "26000"},
            ],
        })
        assert st == 201
        assert gen["po_id"] == "50/TM/XII/2026"
        assert gen["grand_total"] == "97000000"
        assert Path(gen["saved_path"]).exists()

        # 4. Verifikasi masuk payments + detail drawer menyertakan po_document & 2 attachments
        st, detail = req_json("/api/payments/detail?po_id=50/TM/XII/2026")
        assert st == 200
        assert detail["payment"]["total"] == "97000000"
        assert len(detail["attachments"]) == 2
        assert detail["po_document"]["id"] == gen["doc_id"]
        assert len(detail["po_document"]["items"]) == 2

        # 5. Verifikasi download file hasil generate
        with opener.open(base + gen["download_url"], timeout=10) as resp:
            assert resp.status == 200
            raw_docx = resp.read()
            assert raw_docx.startswith(b"PK")  # valid zip/docx

        # 6. Verifikasi sequence sudah naik ke 51
        st, meta2 = req_json("/api/po-photo/meta")
        assert meta2["kertopaten_next_seq"] == 51
    finally:
        server.shutdown()
        server.server_close()
        ctx.close()
