"""Generator & otomasi Surat Pelunasan Kertopaten (.docx) — Varian Biasa & Pelunasan + Fee."""
from __future__ import annotations

import copy
import logging
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .catalog import TEMPLATES_DIR
from .extract import read_text
from .ledger import Ledger
from .models import Payment
from .po_generator import (
    MONTHS_ID,
    ROMAN_MONTHS,
    _clone_paragraph_before,
    _format_kertopaten_item_line,
    format_kertopaten_po_id,
    format_num_id,
    resolve_output_dir,
)
from .reminders import trigger_date
from .service import holidays_from
from .textutil import terbilang_idr

log = logging.getLogger(__name__)

PELUNASAN_TEMPLATE = TEMPLATES_DIR / "kertopaten_pelunasan_base.docx"
PELUNASAN_FEE_TEMPLATE = TEMPLATES_DIR / "kertopaten_pelunasan_fee_base.docx"


def resolve_settlement_dir(cfg: dict, root: Path, settlement_date: date) -> Path:
    """Resolve folder simpan surat pelunasan, mendukung placeholder {year}."""
    st = cfg.get("settlement", {})
    raw = str(st.get("output_dir") or "").strip()
    if not raw:
        raw = str(cfg.get("po_generator", {}).get("kertopaten_output_dir") or "D:/PO/{year}/Generate Pelunasan")
    resolved = raw.replace("{year}", str(settlement_date.year))
    p = Path(resolved)
    return p if p.is_absolute() else (root / p)


def kertopaten_scan_dirs(cfg: dict, root: Path, year: int) -> list[Path]:
    """Kumpulkan folder Kertopaten pada tahun `year` untuk sinkronisasi sequence sm-XX."""
    d_ref = date(year, 1, 1)
    dirs: list[Path] = []
    po_dir = resolve_output_dir(cfg, root, "kertopaten", d_ref)
    st_dir = resolve_settlement_dir(cfg, root, d_ref)
    for cand in (po_dir, po_dir.parent, st_dir):
        if str(year) in str(cand) and cand not in dirs:
            dirs.append(cand)
    return dirs


def extract_po_short_num(po_id: str) -> str:
    """'44/TM/X/2026' -> '44'; fallback ke po_id yang dibersihkan."""
    m = re.match(r"^(\d+)\s*/", (po_id or "").strip())
    if m:
        return m.group(1)
    m2 = re.search(r"(\d+)", po_id or "")
    return m2.group(1) if m2 else re.sub(r"[^\w\-]", "_", po_id or "PO")


def normalize_fees(raw_fees: list[dict] | None, po_total: Decimal) -> tuple[list[dict], Decimal, Decimal]:
    """Validasi daftar potongan Fee (1..N baris) dan hitung (fees_clean, fee_total, net_transfer)."""
    fees: list[dict] = []
    fee_total = Decimal(0)
    for idx, raw in enumerate(raw_fees or [], 1):
        label = str(raw.get("label") or "").strip()
        if not label:
            raise ValueError(f"Periode/bulan Fee baris ke-{idx} wajib diisi (mis. 'September 2026').")
        amt_raw = str(raw.get("amount", "0")).replace(".", "").replace(",", "").strip()
        amt = Decimal(amt_raw)
        if amt <= 0:
            raise ValueError(f"Nominal Fee '{label}' harus lebih dari 0.")
        fee_total += amt
        fees.append({"label": label, "amount": str(amt.quantize(Decimal("1")))})
    if not fees:
        raise ValueError("Minimal 1 baris Fee wajib diisi untuk mode Pelunasan + Fee.")
    if fee_total >= po_total:
        raise ValueError(
            f"Total potongan Fee ({format_num_id(fee_total)}) tidak boleh >= Total PO ({format_num_id(po_total)})."
        )
    net_transfer = (po_total - fee_total).quantize(Decimal("1"))
    return fees, fee_total.quantize(Decimal("1")), net_transfer


def _find_source_po_file(payment: Payment, cfg: dict, root: Path) -> Path | None:
    if not payment.source_file:
        return None
    target_lower = payment.source_file.lower()
    search_roots: list[Path] = []
    for d in cfg.get("inbox", {}).get("dirs", []):
        p = Path(d)
        search_roots.append(p if p.is_absolute() else (root / p))
    for y in {payment.pickup_date.year, payment.pay_date.year}:
        po_dir = resolve_output_dir(cfg, root, payment.vendor, date(y, 1, 1))
        search_roots.extend([po_dir, po_dir.parent])

    seen: set[str] = set()
    for base in search_roots:
        key = str(base).lower()
        if key in seen or not base.exists():
            continue
        seen.add(key)
        direct = base / payment.source_file
        if direct.is_file():
            return direct
        try:
            for f in base.iterdir():
                if f.is_file() and f.name.lower() == target_lower:
                    return f
        except OSError:
            continue
    return None


def extract_items_for_settlement(
    payment: Payment, ledger: Ledger, cfg: dict, root: Path
) -> tuple[list[str], str, str]:
    """Ambil baris rincian item untuk Pelunasan Biasa.

    Mengembalikan (item_lines, total_ton_str, items_source):
    1. 'po_documents' -> dari tabel po_documents + po_line_items (Photo-to-PO)
    2. 'source_file'  -> diekstrak langsung dari file PO asli (.docx / .doc)
    3. 'summary_fallback' -> file tidak ditemukan; tampilkan ringkasan 1 baris
    """
    po_doc = ledger.get_po_document_by_po_id(payment.po_id)
    if po_doc and po_doc.get("items"):
        lines: list[str] = []
        total_kg = Decimal(0)
        for it in po_doc["items"]:
            kg = Decimal(str(it["total_kg"]))
            total_kg += kg
            lines.append(_format_kertopaten_item_line({
                "display_name": it["display_name"],
                "unit_input": it["unit_input"],
                "qty_dec": Decimal(str(it["qty_input"])),
                "total_kg_dec": kg,
                "unit_price_dec": Decimal(str(it["unit_price"])),
                "subtotal_dec": Decimal(str(it["subtotal"])),
            }))
        ton_str = format_num_id((total_kg / Decimal(1000)).normalize())
        return lines, ton_str, "po_documents"

    src = _find_source_po_file(payment, cfg, root)
    if src is not None:
        try:
            text = read_text(src)
            raw_lines = [ln for ln in text.splitlines() if ln.strip()]
            start_i = next((i for i, l in enumerate(raw_lines) if "kios tani makmur" in l.lower()), None)
            end_i = next(
                (i for i, l in enumerate(raw_lines) if (start_i is None or i > start_i) and "jumlah" in l.lower() and "rp" in l.lower()),
                None,
            )
            if start_i is not None and end_i is not None and end_i > start_i + 1:
                item_lines = [l.rstrip() for l in raw_lines[start_i + 1: end_i] if "rp" in l.lower()]
                ton_m = re.search(r"([\d.,]+)\s*Ton", raw_lines[end_i], re.I)
                ton_str = ton_m.group(1) if ton_m else ""
                if item_lines:
                    return item_lines, ton_str, "source_file"
        except Exception as e:
            log.warning("Gagal mengekstrak rincian item dari %s: %s", src, e)

    return [], "", "summary_fallback"


def _set_run(p, text: str, *, size_pt: int | None = 8, bold: bool = False, underline: bool = False) -> None:
    from docx.shared import Pt
    p.text = ""
    r = p.add_run(text)
    r.font.name = "Arial"
    if size_pt is not None:
        r.font.size = Pt(size_pt)
    if bold:
        r.bold = True
    if underline:
        r.underline = True


def _update_common_header_and_transfer(
    doc,
    *,
    settlement_no: str,
    settlement_date: date,
    po_short_num: str,
    transfer_amount: Decimal,
    cfg: dict | None = None,
) -> None:
    pg = (cfg or {}).get("po_generator", {})
    director_name = pg.get("director_name", "Buddy Setiawan")
    director_title = pg.get("director_title", "DIREKTUR")

    # Header P0: Nomor surat & tanggal bayar
    date_right = f"{settlement_date.day:02d}         {MONTHS_ID[settlement_date.month]}           {str(settlement_date.year)[-2:]}"
    _set_run(
        doc.paragraphs[0],
        f"\t\t\tNomor  \t: {settlement_no}\t\t         {date_right}                 ",
        size_pt=None,
    )
    # Header P1: Perihal
    _set_run(
        doc.paragraphs[1],
        f"\t\t\tPerihal \t: Pembayaran / Pelunasan PO.{po_short_num}\t",
        size_pt=None,
    )

    # Row 1: Rincian transfer, JUMLAH, == LUNAS ==, TTD
    r1_paras = list(doc.tables[0].rows[1].cells[0].paragraphs)
    amt_str = format_num_id(transfer_amount)
    tgl_slash = settlement_date.strftime("%d/%m/%Y")

    tr_idx = next((i for i, p in enumerate(r1_paras) if "TR" in p.text and "Kertopaten" in p.text), 0)
    _set_run(
        r1_paras[tr_idx],
        f"Tgl {tgl_slash} : TR  ke A/C. an.  PT. Kertopaten Kencana\t=  Rp {amt_str:>14s},-",
        size_pt=8,
        underline=True,
    )
    jml_idx = next((i for i, p in enumerate(r1_paras) if i > tr_idx and "JUMLAH" in p.text.upper()), 1)
    _set_run(
        r1_paras[jml_idx],
        f"JUMLAH \t   \t\t     =  Rp {amt_str:>13s},-",
        size_pt=8,
        bold=True,
    )
    dir_idx = next((i for i, p in enumerate(r1_paras) if "Buddy Setiawan" in p.text), None)
    if dir_idx is not None:
        _set_run(r1_paras[dir_idx], f" ( {director_name} )", size_pt=8, bold=True)
    title_idx = next((i for i, p in enumerate(r1_paras) if "DIREKTUR" in p.text), None)
    if title_idx is not None:
        _set_run(r1_paras[title_idx], f"       {director_title}", size_pt=8, bold=True)


def generate_kertopaten_pelunasan_docx(
    dest_dir: Path,
    *,
    po_id: str,
    seq_number: int,
    settlement_no: str,
    settlement_date: date,
    po_total: Decimal,
    item_lines: list[str],
    total_ton_str: str,
    cfg: dict | None = None,
) -> Path:
    """Buat file Pelunasan Biasa Kertopaten (.docx) berbasis template resmi sm-50."""
    import docx

    pg = (cfg or {}).get("po_generator", {})
    delivery_line = pg.get("company_delivery_kertopaten", "Kios Tani Makmur – Jl. Kopo No. 316 Bandung")
    po_short = extract_po_short_num(po_id)

    doc = docx.Document(str(PELUNASAN_TEMPLATE))
    _update_common_header_and_transfer(
        doc,
        settlement_no=settlement_no,
        settlement_date=settlement_date,
        po_short_num=po_short,
        transfer_amount=po_total,
        cfg=cfg,
    )

    cell = doc.tables[0].rows[0].cells[0]
    paras = list(cell.paragraphs)
    amt_str = format_num_id(po_total)
    terbilang = terbilang_idr(po_total)

    intro_idx = next((i for i, p in enumerate(paras) if "mentransfer" in p.text.lower()), 2)
    _set_run(
        paras[intro_idx],
        f"Bersama ini kami beritahukan kepada Bapak bahwa kami telah mentransfer sebesar  "
        f"Rp    {amt_str},- ({terbilang}) untuk pelunasan PO No. {po_short} sbb : ",
        size_pt=8,
    )

    po_ref_idx = next((i for i, p in enumerate(paras) if "PO. No." in p.text), 5)
    kios_idx = next((i for i, p in enumerate(paras) if "Kios Tani Makmur" in p.text), 6)
    jumlah_idx = next((i for i, p in enumerate(paras) if "JUMLAH" in p.text.upper()), 12)

    _set_run(paras[po_ref_idx], f"PO. No. {po_id} :", size_pt=8, bold=True)
    _set_run(paras[kios_idx], delivery_line, size_pt=8, bold=True, underline=True)

    style_anchor = paras[kios_idx + 1]
    jumlah_p = paras[jumlah_idx]
    lines_to_write = item_lines or [f"Pelunasan PO. No. {po_id}\t\t\t\t=  Rp {amt_str:>14s},-"]

    for idx, line_text in enumerate(lines_to_write):
        is_last = idx == len(lines_to_write) - 1
        p_new = _clone_paragraph_before(jumlah_p, line_text, underline=is_last)
        src_pPr = style_anchor._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
        dst_pPr = p_new._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
        if src_pPr is not None:
            if dst_pPr is not None:
                p_new._p.remove(dst_pPr)
            p_new._p.insert(0, copy.deepcopy(src_pPr))

    for old_p in paras[kios_idx + 1: jumlah_idx]:
        old_p._p.getparent().remove(old_p._p)

    ton_prefix = f"{total_ton_str:>9s}     Ton     \t" if total_ton_str else "\t\t"
    _set_run(jumlah_p, f"{ton_prefix}         JUMLAH \t\t\t\t\t\t=  Rp {amt_str:>13s},-", size_pt=8, bold=True)

    seq_s = f"{seq_number:02d}" if seq_number < 10 else str(seq_number)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / f"sm-{seq_s} PELUNASAN PO.{po_short}.docx"
    try:
        doc.save(str(out_path))
    except PermissionError:
        ts = datetime.now().strftime("%H%M%S")
        out_path = dest_dir / f"{out_path.stem}_{ts}.docx"
        doc.save(str(out_path))
    return out_path


def generate_kertopaten_pelunasan_fee_docx(
    dest_dir: Path,
    *,
    po_id: str,
    seq_number: int,
    settlement_no: str,
    settlement_date: date,
    po_total: Decimal,
    fees: list[dict],
    fee_total: Decimal,
    net_transfer: Decimal,
    cfg: dict | None = None,
) -> Path:
    """Buat file Pelunasan + Fee Kertopaten (.docx) berbasis template resmi sm-48."""
    import docx

    po_short = extract_po_short_num(po_id)
    doc = docx.Document(str(PELUNASAN_FEE_TEMPLATE))
    _update_common_header_and_transfer(
        doc,
        settlement_no=settlement_no,
        settlement_date=settlement_date,
        po_short_num=po_short,
        transfer_amount=net_transfer,
        cfg=cfg,
    )

    cell = doc.tables[0].rows[0].cells[0]
    paras = list(cell.paragraphs)

    net_str = format_num_id(net_transfer)
    po_str = format_num_id(po_total)
    fee_tot_str = format_num_id(fee_total)
    terbilang = terbilang_idr(net_transfer)

    intro_idx = next((i for i, p in enumerate(paras) if "mentransfer" in p.text.lower()), 2)
    _set_run(
        paras[intro_idx],
        f"Bersama ini kami beritahukan kepada Bapak bahwa kami telah mentransfer sebesar  "
        f"Rp    {net_str},- ({terbilang}) untuk pelunasan PO No. {po_short} sbb : ",
        size_pt=8,
    )

    po_ref_idx = next((i for i, p in enumerate(paras) if "PO. No." in p.text), 4)
    _set_run(
        paras[po_ref_idx],
        f"PO. No. {po_id}:                                                                                                     = Rp {po_str:>13s},-",
        size_pt=8,
    )

    diperhitungkan_idx = next((i for i, p in enumerate(paras) if "diperhitungkan" in p.text.lower()), 6)
    fee_jml_idx = next(
        (i for i, p in enumerate(paras) if i > diperhitungkan_idx and "JUMLAH" in p.text.upper() and "DITRANSFER" not in p.text.upper()),
        8,
    )
    transfer_jml_idx = next(
        (i for i, p in enumerate(paras) if "JUMLAH YG DITRANSFER" in p.text.upper()),
        10,
    )

    style_anchor = paras[diperhitungkan_idx + 1]
    fee_jml_p = paras[fee_jml_idx]

    for idx, f_item in enumerate(fees):
        is_last = idx == len(fees) - 1
        f_amt_str = format_num_id(Decimal(str(f_item["amount"])))
        line_text = (
            f"Fee untuk Tani Makmur bulan {f_item['label']} : \t"
            f"= Rp {f_amt_str:>13s},\t  = Rp {f_amt_str:>13s},-"
        )
        p_new = _clone_paragraph_before(fee_jml_p, line_text, underline=is_last)
        src_pPr = style_anchor._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
        dst_pPr = p_new._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
        if src_pPr is not None:
            if dst_pPr is not None:
                p_new._p.remove(dst_pPr)
            p_new._p.insert(0, copy.deepcopy(src_pPr))

    for old_p in paras[diperhitungkan_idx + 1: fee_jml_idx]:
        old_p._p.getparent().remove(old_p._p)

    _set_run(
        fee_jml_p,
        f"                                                                                     JUMLAH                              = Rp {fee_tot_str:>13s},- ",
        size_pt=8,
        bold=True,
        underline=True,
    )
    _set_run(
        paras[transfer_jml_idx],
        f"\t\t\tJUMLAH YG DITRANSFER \t\t\t\t\t  = Rp {net_str:>13s},-",
        size_pt=8,
        bold=True,
    )

    seq_s = f"{seq_number:02d}" if seq_number < 10 else str(seq_number)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / f"sm-{seq_s} PELUNASAN + Fee PO.{po_short}.docx"
    try:
        doc.save(str(out_path))
    except PermissionError:
        ts = datetime.now().strftime("%H%M%S")
        out_path = dest_dir / f"{out_path.stem}_{ts}.docx"
        doc.save(str(out_path))
    return out_path


def generate_settlement_for_po(
    po_id: str,
    ledger: Ledger,
    cfg: dict,
    root: Path,
    *,
    mode: str = "regular",
    fees: list[dict] | None = None,
    settlement_date: date | None = None,
    seq_override: int | None = None,
    trigger_source: str = "manual_web",
    actor: str = "system",
) -> dict:
    """Buat atau regenerate file pelunasan untuk 1 PO Kertopaten, menjaga shared sequence sm-XX."""
    payment = ledger.get(po_id)
    if not payment:
        raise ValueError(f"PO {po_id} tidak ditemukan di ledger.")
    if payment.vendor.lower() != "kertopaten":
        raise ValueError(f"Surat pelunasan otomatis hanya berlaku untuk vendor Kertopaten (PO ini: {payment.vendor}).")
    if mode not in ("regular", "with_fee"):
        raise ValueError(f"Mode pelunasan tidak valid: {mode}")

    st_date = settlement_date or payment.pay_date
    existing = ledger.get_settlement_by_po(po_id)

    # Tentukan nomor urut: pertahankan seq lama bila revisi di tahun yang sama
    if seq_override is not None:
        seq_num = int(seq_override)
    elif existing and existing["settlement_date"][:4] == str(st_date.year):
        seq_num = int(existing["seq_number"])
    else:
        scan_dirs = kertopaten_scan_dirs(cfg, root, st_date.year)
        seq_num = ledger.peek_next_sequence("kertopaten", st_date.year, scan_dirs=scan_dirs)

    settlement_no = format_kertopaten_po_id(seq_num, st_date)
    dest_dir = resolve_settlement_dir(cfg, root, st_date)
    po_total = Decimal(str(payment.total)).quantize(Decimal("1"))

    items_source = ""
    if mode == "with_fee":
        fees_clean, fee_total, net_transfer = normalize_fees(fees, po_total)
        out_path = generate_kertopaten_pelunasan_fee_docx(
            dest_dir,
            po_id=po_id,
            seq_number=seq_num,
            settlement_no=settlement_no,
            settlement_date=st_date,
            po_total=po_total,
            fees=fees_clean,
            fee_total=fee_total,
            net_transfer=net_transfer,
            cfg=cfg,
        )
    else:
        fees_clean, fee_total, net_transfer = [], Decimal(0), po_total
        item_lines, total_ton_str, items_source = extract_items_for_settlement(payment, ledger, cfg, root)
        out_path = generate_kertopaten_pelunasan_docx(
            dest_dir,
            po_id=po_id,
            seq_number=seq_num,
            settlement_no=settlement_no,
            settlement_date=st_date,
            po_total=po_total,
            item_lines=item_lines,
            total_ton_str=total_ton_str,
            cfg=cfg,
        )

    # Hapus file lama bila nama/lokasi berubah (mis. Pelunasan Biasa -> Pelunasan + Fee atau pindah tahun)
    if existing and existing.get("file_path"):
        old_p = Path(existing["file_path"])
        try:
            if old_p.exists() and old_p.resolve() != out_path.resolve():
                old_p.unlink()
        except OSError as e:
            log.warning("Gagal menghapus file pelunasan lama %s: %s", old_p, e)

    ledger.commit_sequence("kertopaten", st_date.year, seq_num)
    saved = ledger.save_settlement_document({
        "po_id": po_id,
        "vendor": "kertopaten",
        "seq_number": seq_num,
        "settlement_no": settlement_no,
        "settlement_date": st_date.isoformat(),
        "mode": mode,
        "po_total": str(po_total),
        "fees": fees_clean,
        "fee_total": str(fee_total),
        "net_transfer": str(net_transfer),
        "file_name": out_path.name,
        "file_path": str(out_path.resolve()),
        "items_source": items_source,
        "trigger_source": trigger_source,
    })
    ledger.log_audit(po_id, "settlement_generated", actor, {
        "settlement_no": settlement_no,
        "mode": mode,
        "net_transfer": str(net_transfer),
        "file_name": out_path.name,
        "trigger_source": trigger_source,
    })
    log.info("PELUNASAN %s (%s): %s -> %s", po_id, mode, settlement_no, out_path)
    return saved


def run_auto_settlements(
    ledger: Ledger,
    cfg: dict,
    root: Path,
    today: date,
    *,
    dry_run: bool = False,
) -> list[dict]:
    """Otomatis buat file Pelunasan Biasa untuk PO Kertopaten yang masuk H-N (termasuk catch-up)."""
    st_cfg = cfg.get("settlement", {})
    if not st_cfg.get("enabled", True):
        return []
    vendors = {v.lower() for v in st_cfg.get("vendors", ["kertopaten"])}
    lead_days = max(0, int(st_cfg.get("lead_days", 3)))
    hols = holidays_from(cfg)

    results: list[dict] = []
    for p in ledger.all("scheduled"):
        if p.vendor.lower() not in vendors:
            continue
        t_date = trigger_date(p.pay_date, lead_days, hols)
        if t_date > today:
            continue
        if ledger.get_settlement_by_po(p.po_id) is not None:
            continue
        if dry_run:
            results.append({
                "po_id": p.po_id,
                "pay_date": p.pay_date.isoformat(),
                "trigger_date": t_date.isoformat(),
                "po_total": str(p.total),
                "dry_run": True,
            })
            continue
        try:
            saved = generate_settlement_for_po(
                p.po_id, ledger, cfg, root,
                mode="regular",
                trigger_source=f"auto_h{lead_days}",
                actor="scheduler",
            )
            results.append(saved)
        except Exception as e:
            log.exception("Gagal auto-generate pelunasan untuk %s: %s", p.po_id, e)
    return results
