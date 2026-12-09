"""Pipeline OCR Gratis (Zero-Cost) untuk Foto Catatan PO Tulisan Tangan.

Mendukung 4 engine gratis yang dapat dipilih melalui config.toml / Web UI:
- `auto`           : Pilih otomatis engine gratis terbaik yang tersedia.
- `gemini_free`    : Google Gemini Free Tier (REST API stdlib, akurasi tertinggi untuk tulisan tangan).
- `ollama_local`   : Model Vision lokal via Ollama (100% offline, gratis, mis. qwen2.5vl:3b).
- `rapidocr_local` : RapidOCR ONNX lokal + preprocessing bleed-through (100% offline, CPU ringan).
- `ocrspace_free`  : OCR.space Free API Engine 2 (gratis 25.000 req/bulan, REST stdlib).
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .catalog import match_items_to_catalog, parse_and_match_text, parse_handwritten_line

log = logging.getLogger(__name__)
_RAPIDOCR_INSTANCE = None


class OCRError(Exception):
    """Error saat menjalankan engine OCR (ditangani graceful agar user tetap bisa input manual)."""


@dataclass
class OCRResult:
    engine_used: str
    raw_text: str
    structured_items: list[dict] | None = None
    vendor_hint: str | None = None
    warning: str = ""


# ------------------------------------------------------------------ Image Preprocessing
def preprocess_photo_bytes(image_bytes: bytes, enhance_for_classic_ocr: bool = False) -> tuple[bytes, str]:
    """Auto-orientasi EXIF, resize maks 1600px, dan (opsional) hilangkan bayangan kertas bekas."""
    try:
        from PIL import Image, ImageEnhance, ImageOps
    except ImportError:
        # Tanpa Pillow, kirim bytes asli apa adanya
        mime = "image/png" if image_bytes.startswith(b"\x89PNG") else "image/jpeg"
        return image_bytes, mime

    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)
    if img.mode != "RGB":
        img = img.convert("RGB")

    max_side = 1600
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

    if enhance_for_classic_ocr:
        # Hilangkan bayangan tulisan di balik kertas bekas (bleed-through suppression)
        # dengan memotong area gelap tipis / menaikkan kontras tinta hitam pulpen.
        gray = img.convert("L")
        try:
            import numpy as np
            arr = np.asarray(gray, dtype=np.float32)
            # Estimasi latar kertas (persentil ke-85) dan regangkan kontras
            bg = float(np.percentile(arr, 85))
            fg = float(np.percentile(arr, 3))
            denom = max(10.0, bg - fg)
            norm = np.clip((arr - fg) / denom, 0.0, 1.0)
            # Tekan bayangan abu-abu pucat (> 0.68) menjadi putih bersih (1.0)
            cleaned = np.where(norm > 0.68, 1.0, np.power(norm / 0.68, 1.35) * 0.85)
            gray = Image.fromarray((cleaned * 255).astype(np.uint8), mode="L")
        except Exception:
            gray = ImageOps.autocontrast(gray, cutoff=2)
            gray = ImageEnhance.Contrast(gray).enhance(1.6)
        img = gray.convert("RGB")

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue(), "image/jpeg"


# ------------------------------------------------------------------ Vision Prompt (Gemini / Ollama)
def _build_vision_prompt(products: list[dict], vendor_hint: str | None = None) -> str:
    m_names = sorted({p["po_display_name"] for p in products if p["vendor"] == "meroke"})[:35]
    k_names = sorted({p["po_display_name"] for p in products if p["vendor"] == "kertopaten"})[:35]
    hint_line = f"Vendor kemungkinan: {vendor_hint}." if vendor_hint else "Deteksi vendor: 'meroke' atau 'kertopaten'."
    return (
        "Kamu adalah asisten OCR khusus membaca foto catatan tulisan tangan Purchase Order (PO) pupuk di Indonesia.\n"
        "Abaikan bayangan tulisan printer samar di balik kertas bekas dan binder clip.\n"
        f"{hint_line}\n"
        f"Contoh produk Meroke: {', '.join(m_names)}\n"
        f"Contoh produk Kertopaten: {', '.join(k_names)}\n\n"
        "Keluarkan HANYA JSON valid tanpa markdown fence dengan struktur:\n"
        "{\n"
        '  "vendor": "meroke" | "kertopaten",\n'
        '  "raw_text": "teks transkripsi baris demi baris",\n'
        '  "items": [\n'
        '    {"raw_line": "...", "product_query": "nama produk bersih", "pack_kg_hint": 50 | 25 | 5 | 1 | null, "qty": 3000, "unit_hint": "kg" | "ton" | "dus" | ""}\n'
        "  ]\n"
        "}\n"
        "Aturan angka Indonesia: '3.000' artinya 3000 (bukan 3.0), '10.000' artinya 10000, '0,5' artinya 0.5.\n"
        "Jika baris bawah hanya menyebut 'Tawon @ 5kg' setelah 'Tawon 16 @ 1kg', pertahankan teks aslinya di raw_line."
    )


def _extract_json_payload(text: str) -> dict | None:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.S).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(s[start: end + 1])
    except json.JSONDecodeError:
        return None


# ------------------------------------------------------------------ Engine 1: Gemini Free Tier
def _run_gemini_free(image_bytes: bytes, mime: str, products: list[dict], cfg: dict,
                     vendor_hint: str | None = None) -> OCRResult:
    pg = cfg.get("po_generator", {})
    key_env = pg.get("gemini_key_env", "PO_GEMINI_API_KEY")
    api_key = os.environ.get(key_env, "").strip()
    if not api_key:
        raise OCRError(f"API Key Gemini gratis ({key_env}) belum diatur di file .env.")
    model = pg.get("gemini_model", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(api_key)}"
    payload = {
        "contents": [{
            "parts": [
                {"text": _build_vision_prompt(products, vendor_hint)},
                {"inline_data": {"mime_type": mime, "data": base64.b64encode(image_bytes).decode("ascii")}},
            ]
        }],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:300]
        raise OCRError(f"Gemini API HTTP {e.code}: {err_body}") from None
    except Exception as e:
        raise OCRError(f"Gagal menghubungi Gemini API: {e}") from None

    parts = body.get("candidates", [{}])[0].get("content", {}).get("parts", [])
    text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    parsed = _extract_json_payload(text)
    if parsed and isinstance(parsed.get("items"), list):
        return OCRResult(
            engine_used="gemini_free",
            raw_text=str(parsed.get("raw_text") or text),
            structured_items=parsed["items"],
            vendor_hint=parsed.get("vendor") or vendor_hint,
        )
    return OCRResult(engine_used="gemini_free", raw_text=text, vendor_hint=vendor_hint)


# ------------------------------------------------------------------ Engine 2: Ollama Local Vision
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _is_ollama_up(base_url: str) -> bool:
    try:
        with _LOCAL_OPENER.open(base_url.rstrip("/") + "/api/tags", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def _run_ollama_local(image_bytes: bytes, products: list[dict], cfg: dict,
                      vendor_hint: str | None = None) -> OCRResult:
    pg = cfg.get("po_generator", {})
    base_url = pg.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
    model = pg.get("ollama_model", "qwen2.5vl:3b")
    payload = {
        "model": model,
        "prompt": _build_vision_prompt(products, vendor_hint),
        "images": [base64.b64encode(image_bytes).decode("ascii")],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1},
    }
    req = urllib.request.Request(
        f"{base_url}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _LOCAL_OPENER.open(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        raise OCRError(
            f"Ollama lokal ({base_url}, model {model}) tidak merespons: {e}. "
            "Pastikan Ollama berjalan dan jalankan `ollama pull qwen2.5vl:3b`."
        ) from None

    text = str(body.get("response") or "").strip()
    parsed = _extract_json_payload(text)
    if parsed and isinstance(parsed.get("items"), list):
        return OCRResult(
            engine_used="ollama_local",
            raw_text=str(parsed.get("raw_text") or text),
            structured_items=parsed["items"],
            vendor_hint=parsed.get("vendor") or vendor_hint,
        )
    return OCRResult(engine_used="ollama_local", raw_text=text, vendor_hint=vendor_hint)


# ------------------------------------------------------------------ Engine 3: RapidOCR Local (Offline CPU)
def _get_rapidocr():
    global _RAPIDOCR_INSTANCE
    if _RAPIDOCR_INSTANCE is None:
        from rapidocr_onnxruntime import RapidOCR
        _RAPIDOCR_INSTANCE = RapidOCR()
    return _RAPIDOCR_INSTANCE


def _group_boxes_into_lines(boxes: list) -> list[str]:
    """Gabungkan deteksi kata RapidOCR ke baris teks berdasarkan koordinat vertikal (Y)."""
    entries = []
    for item in boxes or []:
        if not item or len(item) < 2:
            continue
        pts, txt = item[0], str(item[1]).strip()
        if not txt:
            continue
        ys = [p[1] for p in pts]
        xs = [p[0] for p in pts]
        y_mid = (min(ys) + max(ys)) / 2.0
        h = max(10.0, max(ys) - min(ys))
        entries.append((y_mid, min(xs), h, txt))

    if not entries:
        return []
    entries.sort(key=lambda e: e[0])
    rows: list[list[tuple[float, float, float, str]]] = []
    for e in entries:
        placed = False
        for row in rows:
            avg_y = sum(x[0] for x in row) / len(row)
            avg_h = sum(x[2] for x in row) / len(row)
            if abs(e[0] - avg_y) <= max(avg_h, e[2]) * 0.72:
                row.append(e)
                placed = True
                break
        if not placed:
            rows.append([e])

    lines = []
    for row in rows:
        row.sort(key=lambda x: x[1])
        lines.append(" ".join(x[3] for x in row))
    return lines


def _run_rapidocr_local(image_bytes: bytes, vendor_hint: str | None = None) -> OCRResult:
    try:
        engine = _get_rapidocr()
    except ImportError:
        raise OCRError(
            "Library `rapidocr-onnxruntime` belum terpasang. "
            "Jalankan `pip install rapidocr-onnxruntime pillow` untuk mengaktifkan OCR offline gratis."
        ) from None

    # Pakai gambar natural (EXIF-rotated + resized) agar tinta pulpen tipis tidak terpotong threshold keras
    prep_bytes, _ = preprocess_photo_bytes(image_bytes, enhance_for_classic_ocr=False)
    result, _ = engine(prep_bytes)
    lines = _group_boxes_into_lines(result)
    raw_text = "\n".join(lines)
    warn = ""
    if not raw_text.strip():
        warn = "RapidOCR tidak mendeteksi teks yang terbaca; silakan cek foto atau gunakan input cepat di kanan."
    else:
        warn = "Hasil dari RapidOCR offline (tulisan tangan kursif disarankan diperiksa cepat sebelum generate)."
    return OCRResult(engine_used="rapidocr_local", raw_text=raw_text, vendor_hint=vendor_hint, warning=warn)


# ------------------------------------------------------------------ Engine 4: OCR.space Free API
def _run_ocrspace_free(image_bytes: bytes, mime: str, cfg: dict, vendor_hint: str | None = None) -> OCRResult:
    pg = cfg.get("po_generator", {})
    key_env = pg.get("ocrspace_key_env", "PO_OCRSPACE_API_KEY")
    api_key = os.environ.get(key_env, "").strip() or "helloworld"
    # Kirim gambar natural (EXIF-rotated + resized) agar angka di kertas bekas tidak terpotong
    prep_bytes, mime = preprocess_photo_bytes(image_bytes, enhance_for_classic_ocr=False)
    b64_uri = f"data:{mime};base64,{base64.b64encode(prep_bytes).decode('ascii')}"
    form = urllib.parse.urlencode({
        "base64Image": b64_uri,
        "language": "eng",
        "isOverlayRequired": "false",
        "isTable": "true",
        "OCREngine": "2",  # Engine 2 paling akurat untuk tulisan tangan kursif
        "scale": "true",
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.ocr.space/parse/image",
        data=form,
        headers={"apikey": api_key, "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        raise OCRError(f"Gagal menghubungi OCR.space Free API: {e}") from None

    if body.get("IsErroredOnProcessing"):
        err = "; ".join(body.get("ErrorMessage") or ["OCR.space gagal memproses gambar."])
        raise OCRError(err)
    parsed_res = body.get("ParsedResults") or []
    raw_lines = []
    for r in parsed_res:
        for ln in str(r.get("ParsedText", "")).splitlines():
            s = ln.strip()
            # Bersihkan catatan demo-key dari OCR.space bila muncul
            if not s or s.startswith("[Note:"):
                continue
            raw_lines.append(s)
    raw_text = "\n".join(raw_lines)
    return OCRResult(engine_used="ocrspace_free", raw_text=raw_text, vendor_hint=vendor_hint)


# ------------------------------------------------------------------ Public Entrypoint
def available_ocr_engines(cfg: dict) -> dict[str, dict[str, Any]]:
    """Laporan ketersediaan setiap engine OCR gratis untuk ditampilkan di UI Pengaturan & Status."""
    pg = cfg.get("po_generator", {})
    gem_env = pg.get("gemini_key_env", "PO_GEMINI_API_KEY")
    ocr_env = pg.get("ocrspace_key_env", "PO_OCRSPACE_API_KEY")
    ollama_url = pg.get("ollama_url", "http://127.0.0.1:11434")

    has_rapid = False
    try:
        import rapidocr_onnxruntime  # noqa: F401
        has_rapid = True
    except ImportError:
        pass

    return {
        "rapidocr_local": {
            "label": "RapidOCR Lokal (100% Offline, Gratis)",
            "ready": has_rapid,
            "cost": "Gratis (Offline)",
            "note": "Siap dipakai tanpa internet" if has_rapid else "Install: pip install rapidocr-onnxruntime pillow",
        },
        "ollama_local": {
            "label": f"Ollama Vision Lokal ({pg.get('ollama_model', 'qwen2.5vl:3b')}, 100% Offline)",
            "ready": _is_ollama_up(ollama_url),
            "cost": "Gratis (Offline)",
            "note": "Server Ollama aktif" if _is_ollama_up(ollama_url) else "Install Ollama & jalankan `ollama pull qwen2.5vl:3b`",
        },
        "gemini_free": {
            "label": "Google Gemini Free Tier (Akurasi Tertinggi Tulisan Tangan)",
            "ready": bool(os.environ.get(gem_env, "").strip()),
            "cost": "Gratis (Free Tier AI Studio)",
            "note": f"API Key {gem_env} terdeteksi" if os.environ.get(gem_env, "").strip() else f"Tambahkan {gem_env} gratis dari aistudio.google.com ke .env",
        },
        "ocrspace_free": {
            "label": "OCR.space Free API (Engine 2)",
            "ready": True,
            "cost": "Gratis (25.000/bln)",
            "note": "Memakai key .env" if os.environ.get(ocr_env, "").strip() else "Memakai demo key publik (disarankan daftar key gratis)",
        },
    }


def extract_po_draft_from_photo(
    image_bytes: bytes,
    products: list[dict],
    cfg: dict,
    *,
    engine_override: str | None = None,
    vendor_hint: str | None = None,
    warehouse_hint: str = "CIBITUNG",
) -> dict:
    """Jalankan pipeline Photo -> Free OCR -> Catalog Fuzzy Match -> Draft PO siap verifikasi."""
    pg = cfg.get("po_generator", {})
    requested = (engine_override or pg.get("ocr_engine") or "auto").strip().lower()
    prep_bytes, mime = preprocess_photo_bytes(image_bytes, enhance_for_classic_ocr=False)

    # Urutan prioritas mode `auto` (semua Rp 0 gratis; utamakan akurasi tulisan tangan terbaik)
    if requested == "auto":
        order = []
        if os.environ.get(pg.get("gemini_key_env", "PO_GEMINI_API_KEY"), "").strip():
            order.append("gemini_free")
        if _is_ollama_up(pg.get("ollama_url", "http://127.0.0.1:11434")):
            order.append("ollama_local")
        order.extend(["ocrspace_free", "rapidocr_local"])
    else:
        order = [requested]

    ocr_res: OCRResult | None = None
    errors: list[str] = []
    for eng in order:
        try:
            if eng == "gemini_free":
                ocr_res = _run_gemini_free(prep_bytes, mime, products, cfg, vendor_hint)
            elif eng == "ollama_local":
                ocr_res = _run_ollama_local(prep_bytes, products, cfg, vendor_hint)
            elif eng == "rapidocr_local":
                ocr_res = _run_rapidocr_local(image_bytes, vendor_hint)
            elif eng == "ocrspace_free":
                ocr_res = _run_ocrspace_free(image_bytes, mime, cfg, vendor_hint)
            else:
                raise OCRError(f"Engine OCR '{eng}' tidak dikenal.")
            break
        except OCRError as e:
            log.warning("OCR engine %s gagal: %s", eng, e)
            errors.append(f"{eng}: {e}")

    if ocr_res is None:
        # Graceful fallback: user tetap bisa mengisi item sambil melihat foto di layar Split-Pane!
        return {
            "engine_used": "manual_fallback",
            "raw_text": "",
            "vendor": (vendor_hint or "meroke").lower(),
            "vendor_confidence": 0.0,
            "items": [],
            "warnings": [
                "OCR otomatis tidak berhasil dijalankan (" + " | ".join(errors) + "). "
                "Foto tetap ditampilkan di panel kiri agar Anda dapat menambahkan baris produk secara manual."
            ],
        }

    warnings: list[str] = []
    if ocr_res.warning:
        warnings.append(ocr_res.warning)

    if ocr_res.structured_items:
        normalized_in = []
        for it in ocr_res.structured_items:
            qty_val = it.get("qty")
            if qty_val is None:
                parsed_line = parse_handwritten_line(str(it.get("raw_line") or ""))
                if parsed_line:
                    normalized_in.append(parsed_line)
                continue
            normalized_in.append({
                "raw_line": str(it.get("raw_line") or f"{it.get('product_query', '')} = {qty_val}"),
                "product_query": str(it.get("product_query") or ""),
                "pack_kg_hint": it.get("pack_kg_hint"),
                "qty": qty_val,
                "unit_hint": str(it.get("unit_hint") or ""),
            })
        matched = match_items_to_catalog(
            normalized_in, products,
            vendor_hint=vendor_hint or ocr_res.vendor_hint,
            warehouse_hint=warehouse_hint,
        )
    else:
        matched = parse_and_match_text(
            ocr_res.raw_text, products,
            vendor_hint=vendor_hint or ocr_res.vendor_hint,
            warehouse_hint=warehouse_hint,
        )

    if not matched["items"]:
        warnings.append("Tidak ada baris item yang terdeteksi otomatis. Silakan tambahkan item secara manual dari katalog.")

    return {
        "engine_used": ocr_res.engine_used,
        "raw_text": ocr_res.raw_text,
        "vendor": matched["vendor"],
        "vendor_confidence": matched["vendor_confidence"],
        "items": matched["items"],
        "warnings": warnings,
    }
