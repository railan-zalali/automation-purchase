"""Generator dokumen PO resmi: Meroke (.xlsx) & Kertopaten (.docx) + penomoran tahunan."""
from __future__ import annotations

import copy
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .catalog import TEMPLATES_DIR
from .ledger import Ledger
from .textutil import DAY_NAMES_ID

MONTHS_ID = [
    "", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]
ROMAN_MONTHS = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
KERTOPATEN_TEMPLATE = TEMPLATES_DIR / "kertopaten_base.docx"


def format_num_id(val: Decimal | float | int) -> str:
    """Format angka Indonesia: titik ribuan, koma desimal bila ada pecahan."""
    d = val if isinstance(val, Decimal) else Decimal(str(val))
    d = d.normalize() if d != 0 else Decimal(0)
    s = format(d, "f")
    if "." in s:
        whole, frac = s.split(".", 1)
        frac = frac.rstrip("0")
        whole_fmt = f"{int(whole):,}".replace(",", ".")
        return f"{whole_fmt},{frac}" if frac else whole_fmt
    return f"{int(s):,}".replace(",", ".")


def format_kertopaten_po_id(seq: int, po_date: date) -> str:
    seq_s = f"{seq:02d}" if seq < 10 else str(seq)
    return f"{seq_s}/TM/{ROMAN_MONTHS[po_date.month]}/{po_date.year}"


def format_meroke_po_id(po_date: date, ledger: Ledger | None = None) -> str:
    base = f"MEROKE-{po_date:%Y%m%d}"
    if ledger is None or ledger.get(base) is None:
        return base
    idx = 2
    while ledger.get(f"{base}-{idx}") is not None:
        idx += 1
    return f"{base}-{idx}"


def normalize_line_items(raw_items: list[dict]) -> tuple[list[dict], Decimal, Decimal]:
    """Validasi & hitung ulang berat total (kg) serta subtotal Rupiah memakai Decimal eksak."""
    items: list[dict] = []
    total_kg_all = Decimal(0)
    grand_total = Decimal(0)
    for raw in raw_items:
        display_name = str(raw.get("display_name") or "").strip()
        if not display_name:
            raise ValueError("Nama produk pada setiap baris wajib diisi.")
        qty = Decimal(str(raw.get("qty_input", "0")).replace(",", ".").strip())
        if qty <= 0:
            raise ValueError(f"Jumlah (qty) untuk '{display_name}' harus lebih dari 0.")
        unit = str(raw.get("unit_input", "ton")).strip().lower()
        if unit not in ("ton", "kg", "dus"):
            raise ValueError(f"Satuan tidak dikenali: {unit}")
        kg_per_dus = Decimal(str(raw.get("kg_per_dus") or 0))
        if unit == "dus":
            if kg_per_dus <= 0:
                raise ValueError(f"Berat per dus (kg_per_dus) untuk '{display_name}' harus > 0.")
            total_kg = qty * kg_per_dus
        elif unit == "ton":
            total_kg = qty * Decimal(1000)
        else:
            total_kg = qty

        price_raw = str(raw.get("unit_price", "0")).replace(".", "").replace(",", "").strip()
        unit_price = Decimal(price_raw)
        if unit_price <= 0:
            raise ValueError(f"Harga satuan untuk '{display_name}' harus lebih dari 0.")

        subtotal = (total_kg * unit_price).quantize(Decimal("1"))
        total_kg_all += total_kg
        grand_total += subtotal
        items.append({
            "product_id": raw.get("product_id"),
            "display_name": display_name,
            "packaging_label": str(raw.get("packaging_label") or "").strip(),
            "qty_input": format(qty.normalize(), "f") if qty != 0 else "0",
            "qty_dec": qty,
            "unit_input": unit,
            "kg_per_dus": float(kg_per_dus),
            "kg_per_dus_dec": kg_per_dus,
            "total_kg": format(total_kg.normalize(), "f") if total_kg != 0 else "0",
            "total_kg_dec": total_kg,
            "unit_price": str(unit_price),
            "unit_price_dec": unit_price,
            "subtotal": str(subtotal),
            "subtotal_dec": subtotal,
            "match_confidence": float(raw.get("match_confidence", 1.0)),
            "raw_ocr_line": str(raw.get("raw_ocr_line") or ""),
        })
    if not items:
        raise ValueError("Minimal 1 item produk wajib diisi sebelum membuat PO.")
    return items, total_kg_all, grand_total


def _unique_path(directory: Path, file_name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / file_name
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    i = 2
    while (directory / f"{stem} ({i}){suffix}").exists():
        i += 1
    return directory / f"{stem} ({i}){suffix}"


def resolve_output_dir(cfg: dict, root: Path, vendor: str, po_date: date) -> Path:
    pg = cfg.get("po_generator", {})
    override = pg.get(f"{vendor.lower()}_output_dir")
    if override:
        raw = str(override).replace("{year}", str(po_date.year))
        p = Path(raw)
        return p if p.is_absolute() else (root / p)
    base_raw = str(pg.get("output_dir", "generated_po")).replace("{year}", str(po_date.year))
    base = Path(base_raw) if Path(base_raw).is_absolute() else (root / base_raw)
    return base / vendor.title() / str(po_date.year)


# ------------------------------------------------------------------ Meroke (.xlsx)
def generate_meroke_xlsx(
    dest_dir: Path,
    items: list[dict],
    po_date: date,
    pickup_date: date,
    driver_name: str,
    vehicle_no: str,
    cfg: dict | None = None,
) -> Path:
    """Buat file PO Meroke (.xlsx) identik dengan layout resmi + formula Excel aktif & total dalam Kg."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, Side

    pg = (cfg or {}).get("po_generator", {})
    company_header = pg.get("company_name_meroke", "PO. TOKO TANI MAKMUR - BANDUNG")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PO"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    col_widths = {
        "A": 7.33, "B": 7.11, "C": 6.55, "D": 1.44, "E": 9.33, "F": 7.33, "G": 2.44,
        "H": 10.55, "I": 8.43, "J": 12.66, "K": 7.11, "L": 12.66, "M": 7.89,
        "N": 3.89, "O": 8.43, "P": 12.66, "Q": 16.11, "R": 3.55,
    }
    for col, w in col_widths.items():
        ws.column_dimensions[col].width = w

    f_title = Font(name="Calibri", size=16, bold=True)
    f_body = Font(name="Calibri", size=14, bold=False)
    f_bold = Font(name="Calibri", size=14, bold=True)
    al_center = Alignment(horizontal="center", vertical="center")
    al_right = Alignment(horizontal="right", vertical="center")
    al_left = Alignment(horizontal="left", vertical="center")
    thin_bottom = Border(bottom=Side(style="thin", color="000000"))

    ws.merge_cells("A1:A2")
    ws.merge_cells("B1:Q1")
    ws.merge_cells("B2:Q2")
    ws["B1"] = company_header
    ws["B1"].font = f_title
    ws["B1"].alignment = al_center
    ws.row_dimensions[1].height = 21.0
    ws.row_dimensions[2].height = 23.4

    # Urutkan: Ton/Kg di atas, Dus di bawah (sama dengan contoh PO Meroke resmi)
    ordered = [i for i in items if i["unit_input"] != "dus"] + [i for i in items if i["unit_input"] == "dus"]

    start_row = 4
    ton_weight_terms: list[str] = []
    dus_e_rows: list[int] = []

    for idx, it in enumerate(ordered):
        r = start_row + idx
        ws.row_dimensions[r].height = 18.0
        price_val = int(it["unit_price_dec"]) if it["unit_price_dec"] == int(it["unit_price_dec"]) else float(it["unit_price_dec"])

        if it["unit_input"] == "dus":
            qty_num = int(it["qty_dec"]) if it["qty_dec"] == int(it["qty_dec"]) else float(it["qty_dec"])
            kpd = int(it["kg_per_dus_dec"]) if it["kg_per_dus_dec"] == int(it["kg_per_dus_dec"]) else float(it["kg_per_dus_dec"])
            ws[f"A{r}"] = qty_num
            ws[f"A{r}"].number_format = "#,##0"
            ws[f"A{r}"].alignment = al_right
            ws[f"B{r}"] = "Dus"
            ws[f"B{r}"].alignment = al_left
            ws[f"C{r}"] = " /"
            ws[f"C{r}"].alignment = al_left
            ws[f"E{r}"] = f"=A{r}*{kpd}"
            ws[f"E{r}"].number_format = "#,##0"
            ws[f"E{r}"].alignment = al_right
            ws[f"F{r}"] = "Kg"
            ws[f"Q{r}"] = f"=E{r}*L{r}"
            dus_e_rows.append(r)
        elif it["unit_input"] == "kg":
            qty_num = int(it["qty_dec"]) if it["qty_dec"] == int(it["qty_dec"]) else float(it["qty_dec"])
            ws[f"E{r}"] = qty_num
            ws[f"E{r}"].number_format = "#,##0.##"
            ws[f"E{r}"].alignment = al_right
            ws[f"F{r}"] = "Kg"
            ws[f"Q{r}"] = f"=E{r}*L{r}"
            dus_e_rows.append(r)
        else:  # ton
            qty_num = int(it["qty_dec"]) if it["qty_dec"] == int(it["qty_dec"]) else float(it["qty_dec"])
            ws.merge_cells(f"A{r}:B{r}")
            ws[f"A{r}"] = qty_num
            ws[f"A{r}"].number_format = "#,##0.##"
            ws[f"A{r}"].alignment = al_right
            ws[f"C{r}"] = "Ton"
            ws[f"Q{r}"] = f"=A{r}*1000*L{r}"
            ton_weight_terms.append(f"A{r}*1000")

        ws[f"H{r}"] = it["display_name"]
        ws[f"K{r}"] = "@ Rp"
        ws[f"L{r}"] = price_val
        ws[f"L{r}"].number_format = "#,##0"
        ws[f"L{r}"].alignment = al_right
        ws[f"M{r}"] = ",-"
        ws[f"M{r}"].alignment = al_left
        ws[f"P{r}"] = "= Rp"
        ws[f"Q{r}"].number_format = "#,##0"
        ws[f"Q{r}"].alignment = al_right
        ws[f"R{r}"] = ",-"
        ws[f"R{r}"].alignment = al_left

        for col_idx in range(1, 19):
            ws.cell(r, col_idx).font = f_body

    last_row = start_row + len(ordered) - 1
    for col_idx in range(1, 19):
        ws.cell(last_row, col_idx).border = thin_bottom

    # Baris Total (dikonfirmasi user: label kolom F = "Kg")
    tot_r = last_row + 1
    ws.row_dimensions[tot_r].height = 24
    ws[f"A{tot_r}"] = "Total "
    ws[f"A{tot_r}"].font = f_bold

    weight_parts = []
    if dus_e_rows:
        weight_parts.append(f"SUM(E{min(dus_e_rows)}:E{max(dus_e_rows)})")
    weight_parts.extend(ton_weight_terms)
    weight_formula = "=" + "+".join(weight_parts) if weight_parts else "=0"

    ws.merge_cells(f"B{tot_r}:E{tot_r}")
    ws[f"B{tot_r}"] = weight_formula
    ws[f"B{tot_r}"].number_format = "#,##0"
    ws[f"B{tot_r}"].alignment = al_center
    ws[f"B{tot_r}"].font = f_bold
    ws[f"F{tot_r}"] = "Kg"
    ws[f"F{tot_r}"].font = f_bold

    ws.merge_cells(f"L{tot_r}:N{tot_r}")
    ws[f"L{tot_r}"] = "Jumlah"
    ws[f"L{tot_r}"].alignment = al_center
    ws[f"L{tot_r}"].font = f_bold
    ws[f"P{tot_r}"] = "= Rp"
    ws[f"P{tot_r}"].font = f_bold
    ws[f"Q{tot_r}"] = f"=SUM(Q{start_row}:Q{last_row})"
    ws[f"Q{tot_r}"].number_format = "#,##0"
    ws[f"Q{tot_r}"].alignment = al_right
    ws[f"Q{tot_r}"].font = f_bold
    ws[f"R{tot_r}"] = ",-"
    ws[f"R{tot_r}"].font = f_bold

    # Footer logistik
    foot_r = tot_r + 3
    pickup_str = f"{DAY_NAMES_ID[pickup_date.weekday()]}, {pickup_date.day} {MONTHS_ID[pickup_date.month]} {pickup_date.year}"
    po_date_str = f"Bandung, {po_date.day:02d} {MONTHS_ID[po_date.month]} {po_date.year}"

    footer_rows = [
        (foot_r, "** Diambil", pickup_str, po_date_str),
        (foot_r + 1, "** Supir ", driver_name, None),
        (foot_r + 2, "** No Mobil", vehicle_no, None),
    ]
    for fr, label, val, right_val in footer_rows:
        ws.row_dimensions[fr].height = 22
        ws[f"A{fr}"] = label
        ws[f"C{fr}"] = ":"
        ws[f"D{fr}"] = val
        ws[f"A{fr}"].font = f_body
        ws[f"C{fr}"].font = f_body
        ws[f"D{fr}"].font = f_body
        if right_val:
            ws[f"P{fr}"] = right_val
            ws[f"P{fr}"].font = f_body

    fname = f"PO MEROKE TGL {po_date.day} {MONTHS_ID[po_date.month]} {po_date.year}.xlsx"
    out_path = _unique_path(dest_dir, fname)
    try:
        wb.save(str(out_path))
    except PermissionError:
        ts = datetime.now().strftime("%H%M%S")
        out_path = dest_dir / f"{out_path.stem}_{ts}.xlsx"
        wb.save(str(out_path))
    finally:
        wb.close()
    return out_path


# ------------------------------------------------------------------ Kertopaten (.docx)
def _format_kertopaten_item_line(it: dict) -> str:
    ton_val = (it["total_kg_dec"] / Decimal(1000)).normalize()
    ton_str = format_num_id(ton_val)
    price_str = format_num_id(it["unit_price_dec"])
    sub_str = format_num_id(it["subtotal_dec"])

    name_part = it["display_name"]
    if it["unit_input"] == "dus":
        qty_dus_str = format_num_id(it["qty_dec"])
        if "dus" not in name_part.lower():
            name_part = f"{name_part} x {qty_dus_str} Dus"

    return f"{ton_str:>10s}\tTon\t{name_part}\t@ Rp {price_str:>7s},-\t\t= Rp {sub_str:>13s},-"


def _clone_paragraph_before(anchor_p, text: str, *, bold: bool = False, underline: bool = False):
    """Sisipkan paragraf baru sebelum `anchor_p` sambil mewarisi style & tab stops-nya."""
    from docx.oxml import OxmlElement
    from docx.text.paragraph import Paragraph

    new_p_el = OxmlElement("w:p")
    # Salin pPr (tab stops, style, spacing) dari anchor_p bila ada
    pPr = anchor_p._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
    if pPr is not None:
        new_p_el.append(copy.deepcopy(pPr))
    anchor_p._p.addprevious(new_p_el)
    p = Paragraph(new_p_el, anchor_p._parent)
    run = p.add_run(text)
    run.font.name = "Arial"
    from docx.shared import Pt
    run.font.size = Pt(8)
    if bold:
        run.bold = True
    if underline:
        run.underline = True
    return p


def generate_kertopaten_docx(
    dest_dir: Path,
    po_id: str,
    seq_number: int,
    items: list[dict],
    total_kg_all: Decimal,
    grand_total: Decimal,
    po_date: date,
    pickup_date: date,
    driver_name: str,
    vehicle_no: str,
    warehouse: str = "CIBITUNG",
    transport_mode: str = "SENDIRI",
    cfg: dict | None = None,
) -> Path:
    """Buat file PO Kertopaten (.docx) berbasis template resmi sm-49 PO KERTOPATEN.docx."""
    import docx
    from docx.shared import Pt

    pg = (cfg or {}).get("po_generator", {})
    delivery_line = pg.get("company_delivery_kertopaten", "Kios Tani Makmur – Jl. Kopo No. 316 Bandung")
    director_name = pg.get("director_name", "Buddy Setiawan")
    director_title = pg.get("director_title", "DIREKTUR")

    doc = docx.Document(str(KERTOPATEN_TEMPLATE))

    # 1. Update Header P0: Nomor PO & Tanggal surat
    p0 = doc.paragraphs[0]
    p0.text = ""
    date_right = f"{po_date.day:02d}         {MONTHS_ID[po_date.month]}          {str(po_date.year)[-2:]}"
    r0 = p0.add_run(f"\t\t\t\tNomor PO. : {po_id}\t         {date_right}")
    r0.font.name = "Arial"

    # 2. Update isi Table 0 Row 0 Cell 0
    cell = doc.tables[0].rows[0].cells[0]
    paras = list(cell.paragraphs)

    kios_idx = next((i for i, p in enumerate(paras) if "Kios Tani Makmur" in p.text), 4)
    jumlah_idx = next((i for i, p in enumerate(paras) if "JUMLAH" in p.text.upper()), 11)
    pickup_idx = next((i for i, p in enumerate(paras) if "Pengambilan" in p.text), None)
    angkut_idx = next((i for i, p in enumerate(paras) if "Angkutan" in p.text), None)
    dir_idx = next((i for i, p in enumerate(paras) if "Buddy Setiawan" in p.text), None)
    title_idx = next((i for i, p in enumerate(paras) if "DIREKTUR" in p.text), None)

    # Update baris tujuan kirim
    paras[kios_idx].text = ""
    rk = paras[kios_idx].add_run(delivery_line)
    rk.font.name = "Arial"
    rk.font.size = Pt(8)
    rk.bold = True
    rk.underline = True

    # Pakai style paragraf item pertama sebagai template tab stops untuk baris item baru
    style_anchor = paras[kios_idx + 1]
    jumlah_p = paras[jumlah_idx]

    # Sisipkan seluruh baris item baru sebelum paragraf JUMLAH (dengan tab stops dari style_anchor)
    for idx, it in enumerate(items):
        is_last = idx == len(items) - 1
        line_text = _format_kertopaten_item_line(it)
        p_new = _clone_paragraph_before(jumlah_p, line_text, underline=is_last)
        # Copy tab stops dari style_anchor (bukan dari jumlah_p)
        src_pPr = style_anchor._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
        dst_pPr = p_new._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
        if src_pPr is not None:
            if dst_pPr is not None:
                p_new._p.remove(dst_pPr)
            p_new._p.insert(0, copy.deepcopy(src_pPr))

    # Hapus paragraf item lama dari template
    for old_p in paras[kios_idx + 1: jumlah_idx]:
        old_p._p.getparent().remove(old_p._p)

    # Update baris JUMLAH (teks HARUS sesuai pola extract.py: 'JUMLAH ... = Rp ...,-')
    total_ton_str = format_num_id((total_kg_all / Decimal(1000)).normalize())
    grand_str = format_num_id(grand_total)
    jumlah_p.text = ""
    rj = jumlah_p.add_run(f"{total_ton_str:>10s}     Ton     \t         JUMLAH \t\t\t\t\t\t=  Rp   {grand_str},-")
    rj.font.name = "Arial"
    rj.font.size = Pt(8)
    rj.bold = True

    # Update baris Pengambilan
    if pickup_idx is not None:
        pp = paras[pickup_idx]
        pp.text = ""
        day_name = DAY_NAMES_ID[pickup_date.weekday()]
        r1 = pp.add_run("Pengambilan : Gudang ")
        r2 = pp.add_run(f"{warehouse.upper()}.")
        r3 = pp.add_run(f" Rencana diambil Hari {day_name}, Tgl {pickup_date.day:02d} {MONTHS_ID[pickup_date.month]} {pickup_date.year}.")
        for r in (r1, r2, r3):
            r.font.name = "Arial"
            r.font.size = Pt(8)
        r2.bold = True

    # Update baris Angkutan
    if angkut_idx is not None:
        pa = paras[angkut_idx]
        pa.text = ""
        ra = pa.add_run(
            f"Angkutan diatur {transport_mode.upper()}. Nomer Mobil : {vehicle_no.upper()}. "
            f"Nama Sopir : {driver_name.upper()}."
        )
        ra.font.name = "Arial"
        ra.font.size = Pt(8)

    # Update tanda tangan bila dikonfigurasi berbeda
    if dir_idx is not None:
        pd = paras[dir_idx]
        pd.text = ""
        rd = pd.add_run(f" ({director_name} )")
        rd.font.name = "Arial"
        rd.font.size = Pt(8)
        rd.bold = True
    if title_idx is not None:
        pt = paras[title_idx]
        pt.text = ""
        rt = pt.add_run(f"      {director_title}")
        rt.font.name = "Arial"
        rt.font.size = Pt(8)
        rt.bold = True

    seq_s = f"{seq_number:02d}" if seq_number < 10 else str(seq_number)
    fname = f"sm-{seq_s} PO KERTOPATEN.docx"
    out_path = _unique_path(dest_dir, fname)
    try:
        doc.save(str(out_path))
    except PermissionError:
        ts = datetime.now().strftime("%H%M%S")
        out_path = dest_dir / f"{out_path.stem}_{ts}.docx"
        doc.save(str(out_path))
    return out_path
