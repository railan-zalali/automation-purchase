"""Master Katalog Produk, Seeder Pricelist CSV, Alias Tulisan Tangan & Fuzzy Matcher."""
from __future__ import annotations

import difflib
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .ledger import Ledger

TEMPLATES_DIR = Path(__file__).parent / "templates"
DEFAULT_PRICELIST_CSV = TEMPLATES_DIR / "default_pricelist.csv"


def _parse_price_id(raw: str) -> Decimal:
    clean = re.sub(r"[^\d]", "", str(raw or ""))
    if not clean:
        raise ValueError(f"Harga tidak valid: {raw!r}")
    return Decimal(clean)


def _extract_pack_kg(text: str) -> float | None:
    """Ambil ukuran kemasan per kantong/unit dari string, mis. '@ 50 Kg', '-25', '1kg'."""
    s = str(text or "").lower()
    # Pola khusus Meroke: @24x1 Kg/Dus -> 1 kg; @24x500 Gr/Dus -> 0.5 kg; @50x5 Kg/Zak -> 5 kg
    m = re.search(r"@\s*\d+\s*x\s*([\d.,]+)\s*(kg|gr|g)\b", s)
    if m:
        val = float(m.group(1).replace(",", "."))
        return val / 1000.0 if m.group(2) in ("gr", "g") else val
    m = re.search(r"@\s*([\d.,]+)\s*(kg|gr|g)\b", s)
    if m:
        val = float(m.group(1).replace(",", "."))
        return val / 1000.0 if m.group(2) in ("gr", "g") else val
    m = re.search(r"-(\d+(?:\.\d+)?)(?:\s*\(|$)", s)
    if m:
        return float(m.group(1))
    m = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(kg|gr)\b", s)
    if m:
        val = float(m.group(1).replace(",", "."))
        return val / 1000.0 if m.group(2) == "gr" else val
    return None


def _compute_kg_per_dus_meroke(packaging: str) -> tuple[str, float]:
    """Tentukan unit_mode ('dus'|'ton') dan kg_per_dus dari kolom Kemasan Meroke."""
    low = (packaging or "").lower()
    if "/dus" in low:
        m = re.search(r"(\d+)\s*x\s*([\d.,]+)\s*(kg|gr|g)", low)
        if m:
            cnt = float(m.group(1))
            per = float(m.group(2).replace(",", "."))
            if m.group(3) in ("gr", "g"):
                per /= 1000.0
            return "dus", round(cnt * per, 4)
        return "dus", 12.0
    if "/sachet" in low:
        return "dus", 1.0
    return "ton", 0.0


def _enrich_kertopaten(catalog_name: str, price: Decimal, info: str, price_date: str) -> dict:
    name_up = catalog_name.strip()
    m_size = re.search(r"-(\d+)(?:\s*\(([^)]+)\))?$", name_up)
    size_num = m_size.group(1) if m_size else ""
    wh_raw = (m_size.group(2) or "").strip().upper() if m_size else ""
    warehouse = wh_raw if wh_raw in ("JAKARTA", "SURABAYA") else "ALL"
    base = name_up[: m_size.start()].strip() if m_size else name_up

    packaging = f"@ {size_num} Kg" if size_num else ""
    aliases: list[str] = [name_up.lower(), base.lower()]
    po_display = f"{base} {packaging}".strip()
    # Dikonfirmasi user: Kertopaten kemasan 1 Kg (dan produk dusan) default ke satuan Dus (20 Kg/dus)
    unit_mode = "dus" if size_num == "1" else "ton"
    kg_per_dus = 20.0  # Dikonfirmasi user: Kertopaten dusan = 20 Kg/dus

    # Mapping nama cetak resmi di PO Kertopaten & singkatan tulisan tangan direktur
    if base == "NPK16BIRU":
        po_display = f"TAWON 16.16.16 @ {size_num} Kg"
        aliases += [
            f"tawon 16 {size_num}kg", "tawon 16", "tawon 16.16.16", "tawon biru",
            "tawon", "npk 16 biru", "npk16biru",
        ]
    elif base == "NPK15PLUS":
        po_display = f"TAWON 15.15.15 @ {size_num} Kg"
        aliases += ["tawon 15", "tawon 15.15.15", "npk 15 plus", "npk15plus"]
    elif base == "NPK16+6":
        po_display = f"NPK 16+6 @ {size_num} Kg"
        aliases += ["npk 16+6", "tawon 16+6", "16+6"]
    elif base == "NPK16+B":
        po_display = f"NPK 16+B @ {size_num} Kg"
        aliases += ["npk 16+b", "16+b", "boron"]
    elif base == "NPK16+ZINC":
        po_display = f"NPK 16+ZINC @ {size_num} Kg"
        aliases += ["npk 16+zinc", "16+zinc", "zinc"]
    elif base == "NPKBOOST":
        po_display = f"NPK BOOST @ {size_num} Kg"
        aliases += ["npk boost", "boost", "booster"]
    elif base == "NPK2766":
        po_display = f"NPK 27-6-6 @ {size_num} Kg"
        aliases += ["npk 2766", "2766", "27-6-6"]
    elif base == "NPK PADI":
        po_display = f"NPK PADI @ {size_num} Kg"
        aliases += ["npk padi", "padi"]
    elif base == "NPK VORIA":
        po_display = f"NPK VORIA @ {size_num} Kg"
        aliases += ["voria", "npk voria"]
    elif base == "KSP":
        po_display = f"KSP @ {size_num} Kg"
        aliases += ["ksp", "ksp 50", f"ksp {warehouse.lower()}"]
    elif base == "ZA KUNING":
        po_display = f"ZA Kuning @ {size_num} Kg"
        aliases += ["za kuning", "za"]
    elif base == "ZA HIJAU":
        po_display = f"ZA Hijau @ {size_num} Kg"
        aliases += ["za hijau"]
    elif base == "CALSIUM":
        po_display = f"Calsium Super @ {size_num} Kg"
        aliases += ["calsium", "kalsium", "calsium super", "kalsium super"]
        unit_mode = "dus"
    elif base == "KANITRO":
        po_display = f"Kanitro @ {size_num} Kg"
        aliases += ["kanitro", "canitro"]
        if size_num in ("1", "2"):
            unit_mode = "dus"
    elif base == "KNO3-TAWON":
        po_display = f"KNO3 Tawon @ {size_num} Kg"
        aliases += ["kno3 tawon", "kno3", "kno 3 tawon"]
        unit_mode = "dus"
    elif base == "KAMAGSUL FOLIAR":
        po_display = f"Kamagsul @ {size_num} Kg"
        aliases += ["kamagsul", "kamagsul foliar", "kamaksul", "kamag"]
        unit_mode = "dus"
    elif base == "MK FOS":
        po_display = f"MK FOS @ {size_num} Kg"
        aliases += ["mk fos", "mkfos", "mkp fos"]
        unit_mode = "dus"
    elif base in ("CANITA", "CALPONIT", "BORATE"):
        po_display = f"{base.title()} @ {size_num} Kg"
        aliases += [base.lower()]
        unit_mode = "dus"
    elif base == "VREA":
        po_display = f"UREA @ {size_num} Kg"
        aliases += ["urea", "vrea"]

    return {
        "vendor": "kertopaten",
        "catalog_name": name_up,
        "po_display_name": po_display,
        "packaging": packaging,
        "unit_mode": unit_mode,
        "kg_per_dus": kg_per_dus,
        "price_per_kg": str(price),
        "warehouse": warehouse,
        "stock_info": info.strip() or "-",
        "aliases": sorted(set(aliases)),
        "price_date": price_date,
        "active": True,
    }


def _enrich_meroke(catalog_name: str, packaging: str, price: Decimal, price_date: str) -> dict:
    raw_name = catalog_name.strip()
    # Koreksi typo yang telah dikonfirmasi user: "Provit Vitai" -> "Provit Maxi"
    is_provit_maxi = raw_name.lower() in ("provit vitai", "provit maxi")
    clean_name = "Provit Maxi" if is_provit_maxi else raw_name

    unit_mode, kg_per_dus = _compute_kg_per_dus_meroke(packaging)
    pack_kg = _extract_pack_kg(packaging)
    size_label = ""
    if pack_kg is not None:
        if pack_kg >= 1:
            size_label = f"@ {int(pack_kg) if pack_kg.is_integer() else pack_kg} Kg"
        else:
            size_label = f"@ {int(round(pack_kg * 1000))} Gr"

    low = clean_name.lower()
    aliases: list[str] = [clean_name.lower(), raw_name.lower()]
    po_display = f"{clean_name} {size_label}".strip() if size_label else clean_name

    if "mutiara npk 16-16-16" in low:
        po_display = f"MUTIARA 16.16.16 {size_label}".strip()
        aliases += ["mutiara 16.16.16", "mutiara 16-16-16", "mutiara 16", "mutiara", "npk mutiara"]
    elif "mutiara grower" in low:
        po_display = f"GROWER {size_label}".strip()
        aliases += ["grower", "mutiara grower", "npk grower", "15-09-20", "15.9.20"]
    elif "mutiara sprinter" in low:
        po_display = f"Sprinter 20.10.10 {size_label}".strip()
        aliases += ["sprinter", "mutiara sprinter", "sprinter 20.10.10", "20-10-10"]
    elif "mutiara professional" in low:
        po_display = f"Mutiara Professional 9.25.25 {size_label}".strip()
        aliases += ["professional", "mutiara professional", "9-25-25"]
    elif "karate plus boroni" in low:
        po_display = f"Karate Plus Boroni {size_label}".strip()
        aliases += ["karate", "karate plus", "boroni", "karate boroni"]
    elif "kalintra" in low or "kalinitra" in low:
        po_display = f"Meroke Kalinitra {size_label}".strip()
        aliases += ["kalinitra", "kalintra", "meroke kalinitra", "meroke kalintra", "kno3 meroke", "kno3"]
    elif "vitaflex" in low:
        po_display = "Vitaflex" if unit_mode == "dus" else f"Vitaflex {size_label}".strip()
        aliases += ["vitaflex", "meroke vitaflex", "vita flex"]
    elif "fe 13% edta" in low:
        po_display = "FE - EDTA" if unit_mode == "dus" else f"FE - EDTA {size_label}".strip()
        aliases += ["fe edta", "fe-edta", "fe - edta", "fe 13% edta", "mikro fe edta"]
    elif "fe 6% eddha" in low:
        po_display = "FE - EDDHA" if unit_mode == "dus" else f"FE - EDDHA {size_label}".strip()
        aliases += ["fe eddha", "fe-eddha", "fe - eddha", "fe 6% eddha"]
    elif "zn 15% edta" in low:
        po_display = "ZN - EDTA" if unit_mode == "dus" else f"ZN - EDTA {size_label}".strip()
        aliases += ["zn edta", "zn-edta", "zn - edta", "zn 15% edta"]
    elif "mn 13% edta" in low:
        po_display = "MN - EDTA" if unit_mode == "dus" else f"MN - EDTA {size_label}".strip()
        aliases += ["mn edta", "mn-edta", "mn - edta", "mn 13% edta"]
    elif "cu 15% edta" in low:
        po_display = "CU - EDTA" if unit_mode == "dus" else f"CU - EDTA {size_label}".strip()
        aliases += ["cu edta", "cu-edta", "cu - edta", "cu 15% edta"]
    elif is_provit_maxi:
        po_display = "Provit Maxi"
        aliases += ["provit maxi", "provit vitai", "provit", "maxi"]
    elif low.startswith("provit "):
        po_display = clean_name
        aliases += [low, low.replace("provit ", "")]
    elif "merokesop" in low:
        po_display = f"Meroke SOP {size_label}".strip()
        aliases += ["meroke sop", "sop"]
    elif "merokemag-s" in low:
        po_display = f"Meroke MAG-S {size_label}".strip()
        aliases += ["meroke mag-s", "mag-s", "mags", "magnesium sulfat"]
    elif "merokemkp" in low:
        po_display = f"Meroke MKP {size_label}".strip()
        aliases += ["meroke mkp", "mkp"]
    elif "merokemap" in low:
        po_display = f"Meroke MAP {size_label}".strip()
        aliases += ["meroke map", "map"]
    elif "merokecpn" in low:
        po_display = f"Meroke CPN {size_label}".strip()
        aliases += ["meroke cpn", "cpn"]
    elif "merokecalnit" in low:
        po_display = f"Meroke Calnit {size_label}".strip()
        aliases += ["meroke calnit", "calnit", "calcinit"]
    elif "merokeflex-g" in low:
        po_display = f"Meroke Flex-G {size_label}".strip()
        aliases += ["meroke flex-g", "flex-g", "flex g"]
    elif "merokemop" in low:
        po_display = f"{clean_name} {size_label}".strip()
        aliases += ["meroke mop", "mop", "kcl", "kcl uzbekistan"]
    elif "merokeza" in low:
        po_display = f"Meroke ZA {size_label}".strip()
        aliases += ["meroke za"]
    elif "meroketsp" in low:
        po_display = f"Meroke TSP {size_label}".strip()
        aliases += ["meroke tsp", "tsp"]
    elif "merokefosfat" in low:
        po_display = f"Meroke FOSFAT {size_label}".strip()
        aliases += ["meroke fosfat", "fosfat"]
    elif "fitoflex" in low:
        po_display = f"Meroke Fitoflex ({packaging})"
        aliases += ["fitoflex", "meroke fitoflex"]

    return {
        "vendor": "meroke",
        "catalog_name": clean_name,
        "po_display_name": po_display,
        "packaging": packaging.strip(),
        "unit_mode": unit_mode,
        "kg_per_dus": kg_per_dus,
        "price_per_kg": str(price),
        "warehouse": "ALL",
        "stock_info": "-",
        "aliases": sorted(set(aliases)),
        "price_date": price_date,
        "active": True,
    }


def parse_pricelist_csv_text(text: str) -> list[dict]:
    """Parse format markdown-table-in-CSV seperti `tableconvert.csv` menjadi daftar produk bersih."""
    vendor: str | None = None
    price_date = ""
    items: list[dict] = []
    seen_exact: set[tuple] = set()
    variant_count: dict[tuple[str, str, str], int] = {}

    for raw_line in text.splitlines():
        line = raw_line.strip().strip('"').strip()
        if not line:
            continue
        if line.startswith("##"):
            low = line.lower()
            if "kertopaten" in low:
                vendor = "kertopaten"
            elif "meroke" in low:
                vendor = "meroke"
            price_date = ""
            continue
        if line.lower().startswith("tanggal harga"):
            price_date = line.split(":", 1)[-1].strip()
            continue
        if not line.startswith("|") or not vendor:
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 4 or not cols[0].isdigit():
            continue

        if vendor == "kertopaten":
            name, price_s, info = cols[1], cols[2], cols[3]
            price = _parse_price_id(price_s)
            key = (vendor, name.lower(), "", str(price))
            if key in seen_exact:
                continue
            seen_exact.add(key)
            items.append(_enrich_kertopaten(name, price, info, price_date))
        elif vendor == "meroke":
            name, pack, price_s = cols[1], cols[2], cols[3]
            price = _parse_price_id(price_s)
            key = (vendor, name.lower(), pack.lower(), str(price))
            if key in seen_exact:
                continue
            seen_exact.add(key)
            item = _enrich_meroke(name, pack, price, price_date)
            # Tandai varian jika nama+kemasan sama tetapi harga berbeda (mis. KCL Uzbekistan 9000 & 9400)
            vkey = (vendor, item["catalog_name"].lower(), item["packaging"].lower())
            variant_count[vkey] = variant_count.get(vkey, 0) + 1
            if variant_count[vkey] > 1:
                item["catalog_name"] = f"{item['catalog_name']} (Varian {variant_count[vkey]})"
                item["po_display_name"] = f"{item['po_display_name']} (Rp {int(price):,})".replace(",", ".")
            items.append(item)

    return items


def seed_default_catalog(ledger: Ledger, csv_path: Path | None = None, force: bool = False) -> int:
    """Seed katalog produk dari CSV default jika tabel `products` masih kosong (atau force=True)."""
    if not force and ledger.count_products() > 0:
        return 0
    src = csv_path or DEFAULT_PRICELIST_CSV
    if not src.exists():
        return 0
    items = parse_pricelist_csv_text(src.read_text(encoding="utf-8-sig"))
    existing = {
        (p["vendor"], p["catalog_name"].lower(), p["packaging"].lower(), p["price_per_kg"]): p["id"]
        for p in ledger.list_products(active_only=False)
    }
    count = 0
    for it in items:
        k = (it["vendor"], it["catalog_name"].lower(), it["packaging"].lower(), it["price_per_kg"])
        if k in existing:
            it["id"] = existing[k]
        ledger.upsert_product(it)
        count += 1
    return count


# ------------------------------------------------------------------ Fuzzy Matcher & Line Parser
def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9.+%\s]", " ", (s or "").lower())).strip()


def _parse_number_id(raw: str) -> Decimal | None:
    s = str(raw or "").strip()
    if not s:
        return None
    # Kasus "3.000", "10.000", "12.000" -> ribuan (bukan 3.0)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    elif "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _clean_ocr_handwriting_line(line: str) -> str:
    """Bersihkan salah baca karakter OCR tulisan tangan yang umum pada catatan PO pupuk."""
    s = re.sub(r"[\t]+", " ", (line or "").strip())
    s = re.sub(r"\s+", " ", s)
    # Typo kemasan: @lkg, 1k9, 149 -> @ 1kg; Sokg, 5okg, 50lg -> 50kg
    s = re.sub(r"@?\s*\b(?:l|I|1)\s*k[g9q]\b", " @ 1kg", s, flags=re.I)
    s = re.sub(r"\b[S5][o0]\s*[kl][g9q]\b", "50kg", s)
    # Typo ribuan dengan huruf o/c: "3.c0oky" -> "3.000kg", "3.00049" -> "3.000kg"
    s = re.sub(r"\b(\d)[.,]([oOcC0]{3})\s*[k4][gy9q]?\b", r"\1.000kg", s)
    s = re.sub(r"\b(\d{1,2})\.00049\b", r"\1.000kg", s)
    # Typo satuan dus: des, dos, ds, du5 -> dus
    s = re.sub(r"\b(d[eou]s|ds|du5)\b", "dus", s, flags=re.I)
    # Typo umum nama produk pada tulisan tangan kursif
    s = re.sub(r"\b(u|cr|gr)ower\b", "Grower", s, flags=re.I)
    s = re.sub(r"\b(t[ao]w[ao][nr])\b", "Tawon", s, flags=re.I)
    s = re.sub(r"\b(m[ou][rt]iara)\b", "Mutiara", s, flags=re.I)
    s = re.sub(r"\b(vifaflex|vitaplex)\b", "Vitaflex", s, flags=re.I)
    s = re.sub(r"\b(fe\s*-\s*eota)\b", "FE - EDTA", s, flags=re.I)
    s = re.sub(r"\b(karnags[eu]l|kamagsel)\b", "Kamagsul", s, flags=re.I)
    s = re.sub(r"\b(kso)\b", "KSP", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def _is_qty_only_line(line: str) -> bool:
    return bool(re.fullmatch(r"[=:\-\s]*\d[\d.,]*\s*(kg|ton|t|dus|dos|des|box|krt|zak|sak)?", line.strip(), re.I))


def _merge_orphan_ocr_lines(raw_lines: list[str]) -> list[str]:
    """Gabungkan pasangan baris yang terpisah secara vertikal oleh OCR (mis. '= 30 dus' lalu 'Provit maxi')."""
    cleaned = [_clean_ocr_handwriting_line(l) for l in raw_lines if l and l.strip()]
    merged: list[str] = []
    i = 0
    while i < len(cleaned):
        cur = cleaned[i]
        nxt = cleaned[i + 1] if i + 1 < len(cleaned) else None
        # Kasus 1: baris sekarang hanya qty ('= 30 dus') dan baris berikutnya nama produk tanpa qty ('Provit maxi')
        if nxt and _is_qty_only_line(cur) and not _is_qty_only_line(nxt) and parse_handwritten_line(nxt) is None:
            merged.append(f"{nxt} = {cur.lstrip('=:- ').strip()}")
            i += 2
            continue
        # Kasus 2: baris sekarang nama produk tanpa qty ('Provit maxi') dan baris berikutnya hanya qty ('= 30 dus')
        if nxt and not _is_qty_only_line(cur) and parse_handwritten_line(cur) is None and _is_qty_only_line(nxt):
            merged.append(f"{cur} = {nxt.lstrip('=:- ').strip()}")
            i += 2
            continue
        merged.append(cur)
        i += 1
    return merged


def parse_handwritten_line(line: str) -> dict | None:
    """Parse satu baris catatan direktur menjadi (product_query, pack_kg_hint, qty, unit_hint)."""
    clean = _clean_ocr_handwriting_line(line)
    if len(clean) < 3 or _is_qty_only_line(clean):
        return None
    # Pisah kiri & kanan berdasarkan '=', ':', atau spasi sebelum angka akhir
    parts = re.split(r"\s*[=:]\s*", clean, maxsplit=1)
    if len(parts) == 2:
        left, right = parts[0].strip(), parts[1].strip()
    else:
        # Coba pisah angka + satuan di ujung kanan
        m_tail = re.search(r"(.+?)\s+(\d[\d.,]*)\s*(kg|ton|t|dus|dos|des|box|krt|zak|sak)?\s*$", clean, re.I)
        if not m_tail:
            return None
        left, right = m_tail.group(1).strip(), f"{m_tail.group(2)} {m_tail.group(3) or ''}".strip()

    m_qty = re.search(r"(\d[\d.,]*)\s*(kg|ton|t|dus|dos|des|box|krt|zak|sak)?", right, re.I)
    if not m_qty:
        return None
    qty = _parse_number_id(m_qty.group(1))
    if qty is None or qty <= 0:
        return None
    unit_raw = (m_qty.group(2) or "").lower()
    if unit_raw in ("dus", "dos", "des", "box", "krt"):
        unit_hint = "dus"
    elif unit_raw in ("ton", "t"):
        unit_hint = "ton"
    elif unit_raw == "kg":
        unit_hint = "kg"
    else:
        unit_hint = ""  # Akan di-infer berdasarkan produk & besaran angka

    # Ambil hint ukuran kemasan dari sisi kiri (mis. "@ 1kg", "25kg", "50 kg", "@ 5kg")
    pack_kg = _extract_pack_kg(left)
    # Bersihkan fragmen kemasan agar sisa teks murni nama produk
    prod_query = re.sub(r"@\s*[\d.,]+\s*(?:kg|gr|g)\b", " ", left, flags=re.I)
    prod_query = re.sub(r"\b[\d.,]+\s*(?:kg|gr)\b", " ", prod_query, flags=re.I)
    prod_query = re.sub(r"[@\-_,]+$", "", prod_query).strip()
    prod_query = re.sub(r"\s+", " ", prod_query).strip()
    if not prod_query:
        prod_query = left

    return {
        "raw_line": clean,
        "product_query": prod_query,
        "pack_kg_hint": pack_kg,
        "qty": qty,
        "unit_hint": unit_hint,
    }


def _score_product(query: str, pack_kg: float | None, unit_hint: str,
                   product: dict, warehouse_hint: str = "CIBITUNG") -> float:
    q = _norm(query)
    if not q:
        return 0.0
    q_tokens = set(q.split())

    candidates = [product["catalog_name"], product["po_display_name"]] + list(product.get("aliases") or [])
    best_name = 0.0
    for c in candidates:
        cn = _norm(c)
        if not cn:
            continue
        if q == cn:
            best_name = max(best_name, 1.0)
        elif q in cn or cn in q:
            ratio = min(len(q), len(cn)) / max(len(q), len(cn))
            best_name = max(best_name, 0.78 + 0.20 * ratio)
        else:
            seq = difflib.SequenceMatcher(None, q, cn).ratio()
            c_tokens = set(cn.split())
            overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens))
            best_name = max(best_name, 0.55 * seq + 0.45 * overlap)

    score = best_name
    prod_pack = _extract_pack_kg(product.get("packaging") or product.get("catalog_name") or "")

    # Bonus / penalti ukuran kemasan (@ 1kg, 5kg, 25kg, 50kg)
    if pack_kg is not None and prod_pack is not None:
        if abs(pack_kg - prod_pack) < 0.01:
            score += 0.22
        else:
            score -= 0.25

    # Bonus / penalti kesesuaian mode Dus vs Ton/Zak
    if unit_hint == "dus":
        if product["unit_mode"] == "dus":
            score += 0.18
        elif prod_pack is not None and prod_pack <= 2:
            score += 0.08
        else:
            score -= 0.15
    elif unit_hint in ("ton", "kg"):
        if product["unit_mode"] == "ton":
            score += 0.08
        elif product["unit_mode"] == "dus" and pack_kg is None:
            score -= 0.12

    # Kesesuaian gudang (KSP-50 Jakarta vs Surabaya)
    wh = (product.get("warehouse") or "ALL").upper()
    if wh != "ALL":
        wh_h = (warehouse_hint or "").upper()
        is_jkt = any(k in wh_h for k in ("CIBITUNG", "JAKARTA", "JKT", "BEKASI"))
        is_sby = any(k in wh_h for k in ("SURABAYA", "SBY"))
        if (wh == "JAKARTA" and is_jkt) or (wh == "SURABAYA" and is_sby):
            score += 0.12
        elif (wh == "JAKARTA" and is_sby) or (wh == "SURABAYA" and is_jkt):
            score -= 0.12

    return round(max(0.0, score), 4)


def _apply_context_carryover(parsed_lines: list[dict]) -> list[dict]:
    """Warisi varian produk dari baris sebelumnya bila baris saat ini generik (mis. 'Tawon 16' -> 'Tawon')."""
    out = []
    prev_query = ""
    for item in parsed_lines:
        cur = dict(item)
        q_low = cur["product_query"].lower().strip()
        if prev_query and q_low in ("tawon", "mutiara", "grower", "npk", "provit"):
            if prev_query.lower().startswith(q_low) and len(prev_query) > len(cur["product_query"]):
                cur["product_query"] = prev_query
        prev_query = cur["product_query"]
        out.append(cur)
    return out


def match_items_to_catalog(
    raw_items: list[dict],
    products: list[dict],
    vendor_hint: str | None = None,
    warehouse_hint: str = "CIBITUNG",
) -> dict:
    """Cocokkan daftar item hasil OCR ke katalog, auto-deteksi vendor, hitung berat & subtotal."""
    enriched = _apply_context_carryover(raw_items)
    vendors_avail = sorted({p["vendor"] for p in products})

    # 1. Tentukan vendor terbaik bila tidak dikunci oleh user
    selected_vendor = vendor_hint.lower() if vendor_hint and vendor_hint.lower() in vendors_avail else None
    vendor_scores: dict[str, float] = {}
    if not selected_vendor and vendors_avail:
        for v in vendors_avail:
            v_prods = [p for p in products if p["vendor"] == v]
            tot = 0.0
            for it in enriched:
                best = max(
                    (_score_product(it["product_query"], it.get("pack_kg_hint"), it.get("unit_hint", ""), p, warehouse_hint)
                     for p in v_prods),
                    default=0.0,
                )
                tot += best
            vendor_scores[v] = round(min(1.0, tot / max(1, len(enriched))), 4)
        selected_vendor = max(vendor_scores, key=vendor_scores.get)
    else:
        selected_vendor = selected_vendor or (vendors_avail[0] if vendors_avail else "meroke")
        vendor_scores[selected_vendor] = 1.0

    v_prods = [p for p in products if p["vendor"] == selected_vendor]
    matched_items: list[dict] = []

    for it in enriched:
        qty = Decimal(str(it["qty"]))
        unit_hint = (it.get("unit_hint") or "").lower()
        pack_kg = it.get("pack_kg_hint")

        best_p, best_score = None, 0.0
        for p in v_prods:
            sc = _score_product(it["product_query"], pack_kg, unit_hint, p, warehouse_hint)
            if sc > best_score:
                best_score = sc
                best_p = p

        # Infer satuan jika tidak tertulis eksplisit di catatan
        if unit_hint in ("ton", "kg", "dus"):
            unit_in = unit_hint
        elif best_p and best_p["unit_mode"] == "dus" and qty < 200:
            unit_in = "dus"
        elif qty >= 100:
            unit_in = "kg"
        else:
            unit_in = "ton"

        # Normalisasi tampilan qty untuk baris kg besar (mis. 3.000 kg -> 3 Ton)
        qty_display = qty
        unit_display = unit_in
        if unit_in == "kg" and qty >= 100:
            qty_display = (qty / Decimal(1000)).normalize()
            # Hindari notasi ilmiah seperti 1E+1
            qty_display = Decimal(format(qty_display, "f"))
            unit_display = "ton"

        kg_per_dus = float(best_p["kg_per_dus"]) if best_p else (20.0 if selected_vendor == "kertopaten" else 12.0)
        if unit_display == "dus" and kg_per_dus <= 0:
            kg_per_dus = 20.0 if selected_vendor == "kertopaten" else (24.0 if pack_kg == 1.0 else 12.0)

        if unit_display == "ton":
            total_kg = qty_display * Decimal(1000)
        elif unit_display == "dus":
            total_kg = qty_display * Decimal(str(kg_per_dus))
        else:
            total_kg = qty_display

        price = Decimal(best_p["price_per_kg"]) if (best_p and best_score >= 0.45) else Decimal(0)
        subtotal = (total_kg * price).quantize(Decimal("1"))

        matched_items.append({
            "product_id": best_p["id"] if (best_p and best_score >= 0.45) else None,
            "catalog_name": best_p["catalog_name"] if best_p else it["product_query"],
            "display_name": best_p["po_display_name"] if (best_p and best_score >= 0.45) else it["product_query"],
            "packaging_label": best_p["packaging"] if best_p else "",
            "qty_input": format(qty_display, "f"),
            "unit_input": unit_display,
            "kg_per_dus": kg_per_dus if unit_display == "dus" else 0.0,
            "total_kg": format(total_kg.normalize(), "f") if total_kg != 0 else "0",
            "unit_price": str(price),
            "subtotal": str(subtotal),
            "stock_info": best_p["stock_info"] if best_p else "-",
            "match_confidence": round(min(1.0, best_score), 4),
            "raw_ocr_line": it.get("raw_line", ""),
        })

    return {
        "vendor": selected_vendor,
        "vendor_confidence": vendor_scores.get(selected_vendor, 0.0),
        "vendor_scores": vendor_scores,
        "items": matched_items,
    }


def parse_and_match_text(
    raw_text: str,
    products: list[dict],
    vendor_hint: str | None = None,
    warehouse_hint: str = "CIBITUNG",
) -> dict:
    """Parse multi-baris teks hasil OCR menjadi draft PO terstruktur."""
    merged_lines = _merge_orphan_ocr_lines((raw_text or "").splitlines())
    parsed = []
    for line in merged_lines:
        item = parse_handwritten_line(line)
        if item:
            parsed.append(item)
        elif not _is_qty_only_line(line) and len(line) >= 3:
            # Tetap tampilkan baris produk yang qty-nya gagal terbaca OCR (qty=1, confidence rendah)
            # agar user tinggal mengisi angkanya di UI tanpa harus mengetik ulang nama produk!
            parsed.append({
                "raw_line": line,
                "product_query": line,
                "pack_kg_hint": _extract_pack_kg(line),
                "qty": Decimal("1"),
                "unit_hint": "",
                "qty_missing": True,
            })
    res = match_items_to_catalog(parsed, products, vendor_hint=vendor_hint, warehouse_hint=warehouse_hint)
    for src, dst in zip(parsed, res["items"]):
        if src.get("qty_missing"):
            dst["match_confidence"] = min(dst["match_confidence"], 0.55)
            dst["raw_ocr_line"] = f"{dst['raw_ocr_line']} (qty tidak terbaca — mohon isi manual)"
    return res
