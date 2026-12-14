(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const DAYS_ID = ["Minggu", "Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu"];
  const ROMAN = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"];
  const CATALOG_PAGE_SIZE = 20;

  const pState = {
    meta: null,
    products: [],
    catalogFiltered: [],
    catalogVendor: "all",
    catalogQuery: "",
    catalogPage: 1,
    // Current Photo-to-PO draft state
    photoB64: "",
    photoName: "",
    photoDataUrl: "",
    zoom: 1,
    rotate: 0,
    ocrEngineUsed: "",
    ocrRawText: "",
    items: [],
    nextSeq: 1,
    schedTimer: null,
  };

  function app() {
    return window.POApp;
  }

  function fmtIdr(n) {
    const num = Math.round(Number(n) || 0);
    return "Rp " + num.toLocaleString("id-ID");
  }

  function fmtNum(n) {
    const num = Number(n) || 0;
    return num.toLocaleString("id-ID", { maximumFractionDigits: 3 });
  }

  function formatKertoId(seq, isoDate) {
    const d = isoDate ? new Date(isoDate + "T00:00:00") : new Date();
    const s = seq < 10 ? "0" + seq : String(seq);
    return `${s}/TM/${ROMAN[d.getMonth() + 1]}/${d.getFullYear()}`;
  }

  function compressImageFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = reject;
      reader.onload = () => {
        const dataUrl = String(reader.result || "");
        const img = new Image();
        img.onerror = () => resolve({
          b64: dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl,
          dataUrl,
          name: file.name || "catatan_po.jpg",
        });
        img.onload = () => {
          const maxSide = 1600;
          let { width: w, height: h } = img;
          if (Math.max(w, h) > maxSide) {
            const scale = maxSide / Math.max(w, h);
            w = Math.round(w * scale);
            h = Math.round(h * scale);
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          canvas.getContext("2d").drawImage(img, 0, 0, w, h);
          const outUrl = canvas.toDataURL("image/jpeg", 0.9);
          resolve({
            b64: outUrl.split(",", 2)[1],
            dataUrl: outUrl,
            name: (file.name || "catatan_po.jpg").replace(/\.[^.]+$/, "") + ".jpg",
          });
        };
        img.src = dataUrl;
      };
      reader.readAsDataURL(file);
    });
  }

  function setWorkbenchMode(active) {
    $("#photo-capture-card").classList.toggle("hidden", active);
    $("#photo-active-bar").classList.toggle("hidden", !active);
    $("#photo-workbench").classList.toggle("hidden", !active);
  }

  // ------------------------------------------------------------------ Meta & Recent Docs
  async function loadMeta() {
    const { api, toast } = app();
    try {
      const m = await api("/api/po-photo/meta");
      pState.meta = m;
      pState.products = m.products || [];
      pState.nextSeq = m.kertopaten_next_seq || 1;
      if ($("#po-ocr-engine") && m.defaults?.ocr_engine) {
        $("#po-ocr-engine").value = m.defaults.ocr_engine;
      }
      renderRecentDocs(m.recent_documents || []);
    } catch (err) {
      toast(err.message, true);
    }
  }

  function renderRecentDocs(docs) {
    const { esc } = app();
    const tbody = $("#po-docs-tbody");
    if (!tbody) return;
    if (!docs.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:22px;">Belum ada dokumen PO yang dibuat dari foto.</td></tr>`;
      return;
    }
    tbody.innerHTML = docs.map((d) => `
      <tr>
        <td class="mono">${esc(d.po_date)}</td>
        <td><span class="vendor-tag v-${esc(d.vendor)}">${esc(d.vendor)}</span></td>
        <td class="mono"><strong>${esc(d.po_id)}</strong></td>
        <td>${esc(d.generated_file_name)}</td>
        <td class="num mono">${fmtNum(d.total_weight_kg)}</td>
        <td class="num mono">${fmtIdr(d.grand_total)}</td>
        <td class="right">
          <a class="btn btn-secondary btn-sm" href="/api/po-documents/${d.id}/download" target="_blank">⬇ Unduh</a>
        </td>
      </tr>`).join("");
  }

  // ------------------------------------------------------------------ Photo Capture & OCR
  async function handlePhotoFile(file) {
    if (!file) return;
    const { toast } = app();
    try {
      const compressed = await compressImageFile(file);
      pState.photoB64 = compressed.b64;
      pState.photoName = compressed.name;
      pState.photoDataUrl = compressed.dataUrl;
      pState.zoom = 1;
      pState.rotate = 0;
      showPhotoPreview();
      await runPhotoOCR();
    } catch (err) {
      toast("Gagal membaca file gambar: " + err.message, true);
    }
  }

  function showPhotoPreview() {
    const img = $("#photo-preview-img");
    const empty = $("#photo-empty-hint");
    if (pState.photoDataUrl) {
      img.src = pState.photoDataUrl;
      img.classList.remove("hidden");
      empty.classList.add("hidden");
      $("#photo-file-meta").textContent = pState.photoName;
      applyImgTransform();
    } else {
      img.classList.add("hidden");
      empty.classList.remove("hidden");
      $("#photo-file-meta").textContent = "Tanpa foto (mode form)";
    }
    $("#po-success-card").classList.add("hidden");
    setWorkbenchMode(true);
  }

  function applyImgTransform() {
    const img = $("#photo-preview-img");
    img.style.transform = `scale(${pState.zoom}) rotate(${pState.rotate}deg)`;
    $("#img-zoom-label").textContent = `${Math.round(pState.zoom * 100)}%`;
  }

  async function runPhotoOCR() {
    const { api, esc, toast } = app();
    if (!pState.photoB64) {
      toast("Belum ada foto yang diunggah.", true);
      return;
    }
    $("#photo-active-info").innerHTML = `⏳ Membaca foto <strong>${esc(pState.photoName)}</strong> &amp; mencocokkan katalog harga...`;

    try {
      if (!pState.meta) await loadMeta();
      const engine = $("#po-ocr-engine").value;
      const vendorHint = $("#po-vendor-hint").value;
      const res = await api("/api/po-photo/parse", {
        method: "POST",
        body: JSON.stringify({
          image_b64: pState.photoB64,
          file_name: pState.photoName,
          ocr_engine: engine,
          vendor_hint: vendorHint,
          warehouse: $("#po-warehouse").value || pState.meta?.defaults?.warehouse || "CIBITUNG",
        }),
      });

      pState.ocrEngineUsed = res.engine_used || engine;
      pState.ocrRawText = res.raw_text || "";
      pState.nextSeq = res.kertopaten_next_seq || pState.nextSeq;
      $("#ocr-raw-pre").textContent = pState.ocrRawText || "(Tidak ada teks mentah)";

      const items = (res.items || []).map((it) => ({ ...it, _editName: !it.product_id }));
      pState.items = items.length ? items : [makeEmptyItem(res.vendor || "meroke")];

      initEditorHeader(res.vendor || "meroke", res);
      renderItemsList();
      recalcTotals();
      updateSchedulePreview();

      const confPct = Math.round((res.vendor_confidence || 0) * 100);
      $("#po-vendor-detect-note").textContent =
        `Vendor terdeteksi: ${(res.vendor || "").toUpperCase()} (${confPct}%) • Cek angka & produk lalu klik Buat PO`;
      $("#photo-active-info").innerHTML =
        `✓ <strong>${esc(pState.photoName)}</strong> &bull; Engine: <code>${esc(pState.ocrEngineUsed)}</code> &bull; <strong>${items.length} baris</strong> terdeteksi`;

      renderWarnings(res.warnings || []);
      toast(`OCR selesai (${items.length} item terdeteksi).`);
    } catch (err) {
      $("#photo-active-info").innerHTML = `<span style="color:var(--accent-danger);">✕ ${esc(err.message)}</span>`;
      toast(err.message, true);
    }
  }

  function openBlankForm() {
    const vendor = $("#po-vendor-hint").value === "kertopaten" ? "kertopaten" : "meroke";
    pState.photoB64 = "";
    pState.photoName = "";
    pState.photoDataUrl = "";
    pState.ocrEngineUsed = "manual";
    pState.ocrRawText = "";
    pState.items = [makeEmptyItem(vendor)];
    showPhotoPreview();
    initEditorHeader(vendor, {});
    renderItemsList();
    recalcTotals();
    updateSchedulePreview();
    renderWarnings([]);
    $("#photo-active-info").innerHTML = `✎ Mode Form Manual Tanpa Foto &bull; Pilih produk dari katalog di bawah`;
  }

  function makeEmptyItem(vendor) {
    return {
      product_id: null,
      display_name: "",
      packaging_label: "",
      qty_input: "1",
      unit_input: "ton",
      kg_per_dus: vendor === "kertopaten" ? 20 : 12,
      total_kg: "1000",
      unit_price: "0",
      subtotal: "0",
      stock_info: "-",
      match_confidence: 1.0,
      raw_ocr_line: "",
      _editName: false,
    };
  }

  function initEditorHeader(vendor, res) {
    const m = pState.meta || {};
    const def = m.defaults || {};
    $("#po-vendor").value = vendor;
    $("#po-date").value = m.today || new Date().toISOString().slice(0, 10);
    $("#po-pickup-date").value = m.default_pickup_date || $("#po-date").value;
    $("#po-driver").value = $("#po-driver").value || def.driver_name || "Surya";
    $("#po-vehicle").value = $("#po-vehicle").value || def.vehicle_no || "D-8401-ED";
    $("#po-warehouse").value = def.warehouse || "CIBITUNG";
    $("#po-transport").value = def.transport_mode || "SENDIRI";
    applyVendorModeUI(res);
    updatePickupDayLabel();
  }

  function applyVendorModeUI(res = {}) {
    const vendor = $("#po-vendor").value;
    const isKerto = vendor === "kertopaten";
    $$(".kerto-only").forEach((el) => el.classList.toggle("hidden", !isKerto));
    $("#po-output-format-chip").textContent = isKerto ? "Word (.docx)" : "Excel (.xlsx)";
    $("#btn-po-generate").textContent = isKerto
      ? "✓ Buat PO Kertopaten (.docx) & Jadwalkan"
      : "✓ Buat PO Meroke (.xlsx) & Jadwalkan";

    if (isKerto) {
      $("#po-number").value = res.kertopaten_suggested_po_id || formatKertoId(pState.nextSeq, $("#po-date").value);
      $("#po-number").placeholder = "50/TM/XII/2026";
    } else {
      const dt = ($("#po-date").value || "").replace(/-/g, "");
      $("#po-number").value = res.meroke_suggested_po_id || (dt ? `MEROKE-${dt}` : "");
      $("#po-number").placeholder = "MEROKE-20261209";
    }
  }

  function updatePickupDayLabel() {
    const v = $("#po-pickup-date").value;
    if (!v) return;
    const d = new Date(v + "T00:00:00");
    $("#po-pickup-day-label").textContent = DAYS_ID[d.getDay()];
  }

  function renderWarnings(ocrWarnings = []) {
    const { esc } = app();
    const box = $("#po-warnings-box");
    const warns = [...ocrWarnings];
    const confItems = pState.items.filter((it) => (it.stock_info || "").toUpperCase().includes("KONFIRMASI"));
    if (confItems.length) {
      warns.push(
        `Perlu konfirmasi stok ke supplier untuk: ${confItems.map((x) => x.display_name || x.catalog_name).join(", ")}.`
      );
    }
    const lowItems = pState.items.filter((it) => Number(it.match_confidence ?? 1) < 0.65);
    if (lowItems.length) {
      warns.push(`${lowItems.length} baris bertanda merah/kuning perlu dicek kembali angkanya terhadap foto.`);
    }
    if (!warns.length) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML = warns.map((w) => `<div>⚠ ${esc(w)}</div>`).join("");
  }

  // ------------------------------------------------------------------ Structured Line-Item Cards (Zero Overflow!)
  function vendorProducts() {
    const v = $("#po-vendor").value;
    return pState.products.filter((p) => p.vendor === v);
  }

  function renderItemsList() {
    const { esc } = app();
    const container = $("#po-items-list");
    const prods = vendorProducts();
    $("#po-items-count").textContent = String(pState.items.length);

    if (!pState.items.length) {
      container.innerHTML = `<div class="muted" style="text-align:center;padding:24px;border:1px dashed var(--border-strong);border-radius:8px;">Belum ada item. Klik <strong>+ Tambah Baris</strong> di atas.</div>`;
      return;
    }

    container.innerHTML = pState.items.map((it, idx) => {
      const conf = Number(it.match_confidence ?? 1);
      const confCls = conf >= 0.85 ? "is-high-conf" : conf >= 0.6 ? "is-med-conf" : "is-low-conf";
      const dotCls = conf >= 0.85 ? "conf-high" : conf >= 0.6 ? "conf-med" : "conf-low";
      const stock = (it.stock_info || "-").trim();
      const stockBadge = stock && stock !== "-"
        ? `<span class="stock-pill ${stock.includes("READY") ? "stock-ready" : stock.includes("KONFIRMASI") ? "stock-warn" : "stock-neutral"}">${esc(stock)}</span>`
        : "";
      const isDus = it.unit_input === "dus";

      const opts = `<option value="">— Pilih produk katalog —</option>` +
        prods.map((p) => {
          const sel = Number(it.product_id) === p.id ? "selected" : "";
          const whTag = p.warehouse && p.warehouse !== "ALL" ? ` [${p.warehouse}]` : "";
          return `<option value="${p.id}" ${sel}>${esc(p.po_display_name)}${esc(whTag)} • Rp ${Number(p.price_per_kg).toLocaleString("id-ID")}</option>`;
        }).join("");

      return `
        <div class="po-item-card ${confCls}" data-idx="${idx}" draggable="true">
          <div class="po-item-top">
            <span class="item-drag-handle" title="Seret untuk geser urutan produk" aria-label="Geser urutan">⠿</span>
            <div class="item-order-btns">
              <button type="button" class="icon-btn icon-btn-xs item-move-up" title="Geser ke atas" ${idx === 0 ? "disabled" : ""}>↑</button>
              <button type="button" class="icon-btn icon-btn-xs item-move-down" title="Geser ke bawah" ${idx === pState.items.length - 1 ? "disabled" : ""}>↓</button>
            </div>
            <span class="po-item-num" title="Kecocokan ${Math.round(conf * 100)}%">
              <i class="conf-dot ${dotCls}"></i>#${idx + 1}
            </span>
            <select class="input item-prod-sel">${opts}</select>
            <button type="button" class="icon-btn icon-btn-sm item-toggle-name" title="Ubah nama cetak di dokumen PO">✎</button>
            <div class="po-item-subtotal item-sub-cell">${fmtIdr(it.subtotal)}</div>
            <button type="button" class="icon-btn icon-btn-sm item-del" title="Hapus baris">✕</button>
          </div>

          <div class="po-item-custom-name ${it._editName ? "" : "hidden"}">
            <input type="text" class="input item-name-inp" value="${esc(it.display_name)}" placeholder="Nama cetak khusus pada file PO..." />
          </div>

          <div class="po-item-bottom">
            <label class="po-field-inline po-field-qty">
              <span>Qty</span>
              <input type="number" step="any" min="0.001" class="input mono item-qty" value="${esc(it.qty_input)}" />
            </label>
            <label class="po-field-inline po-field-unit">
              <span>Satuan</span>
              <select class="input item-unit">
                <option value="ton" ${it.unit_input === "ton" ? "selected" : ""}>Ton</option>
                <option value="kg" ${it.unit_input === "kg" ? "selected" : ""}>Kg</option>
                <option value="dus" ${it.unit_input === "dus" ? "selected" : ""}>Dus</option>
              </select>
            </label>
            ${isDus ? `
            <label class="po-field-inline po-field-kpd">
              <span>Kg / Dus</span>
              <input type="number" step="0.5" min="1" class="input mono item-kpd" value="${esc(it.kg_per_dus || 20)}" />
            </label>` : ""}
            <div class="po-field-inline">
              <span>Total Berat</span>
              <div class="po-kg-pill item-kg-cell">${fmtNum(it.total_kg)} Kg</div>
            </div>
            <label class="po-field-inline po-field-price">
              <span>Harga / Kg (Rp)</span>
              <input type="number" step="50" min="0" class="input mono right item-price" value="${esc(it.unit_price)}" />
            </label>
            ${stockBadge ? `<div style="align-self:center;">${stockBadge}</div>` : ""}
          </div>

          ${it.raw_ocr_line ? `
          <div class="po-item-ocr-hint">
            <span>OCR: <code class="mono">${esc(it.raw_ocr_line)}</code></span>
            <span>Nama cetak: <strong>${esc(it.display_name || "-")}</strong></span>
          </div>` : ""}
        </div>`;
    }).join("");
  }

  function recalcRow(idx) {
    const it = pState.items[idx];
    if (!it) return;
    const qty = Number(String(it.qty_input).replace(",", ".")) || 0;
    const kpd = Number(it.kg_per_dus) || 0;
    let kg = 0;
    if (it.unit_input === "ton") kg = qty * 1000;
    else if (it.unit_input === "dus") kg = qty * kpd;
    else kg = qty;

    const price = Number(it.unit_price) || 0;
    const sub = Math.round(kg * price);
    it.total_kg = String(Math.round(kg * 1000) / 1000);
    it.subtotal = String(sub);

    const card = $(`#po-items-list .po-item-card[data-idx="${idx}"]`);
    if (card) {
      card.querySelector(".item-kg-cell").textContent = `${fmtNum(kg)} Kg`;
      card.querySelector(".item-sub-cell").textContent = fmtIdr(sub);
    }
    recalcTotals();
  }

  function recalcTotals() {
    let totalKg = 0;
    let grandTotal = 0;
    for (const it of pState.items) {
      totalKg += Number(it.total_kg) || 0;
      grandTotal += Number(it.subtotal) || 0;
    }
    const tons = totalKg / 1000;
    $("#po-total-weight").textContent = `${fmtNum(totalKg)} Kg (${fmtNum(tons)} Ton)`;
    $("#po-grand-total").textContent = fmtIdr(grandTotal) + ",-";
  }

  function updateSchedulePreview() {
    clearTimeout(pState.schedTimer);
    pState.schedTimer = setTimeout(async () => {
      const { api, esc } = app();
      const vendor = $("#po-vendor").value;
      const pickup = $("#po-pickup-date").value;
      const poId = $("#po-number").value.trim() || "PREVIEW";
      const el = $("#po-schedule-preview");
      if (!vendor || !pickup) return;
      try {
        const res = await api("/api/po-photo/preview-schedule", {
          method: "POST",
          body: JSON.stringify({ vendor, pickup_date: pickup, po_id: poId }),
        });
        const cleanAdj = (res.adjustments || []).map((a) => a.replace(/->/g, "→"));
        const adj = cleanAdj.length ? ` • ${cleanAdj.join("; ")}` : " • Tepat hari kerja ✓";
        el.innerHTML = `📅 Jadwal Bayar Otomatis (H+${res.payment_days}): <strong>${esc(res.pay_day)}, ${esc(res.pay_date)}</strong>${esc(adj)}`;
      } catch (err) {
        el.textContent = "⚠ " + err.message;
      }
    }, 150);
  }

  // ------------------------------------------------------------------ Generate Final PO
  async function generateFinalPO() {
    const { api, esc, toast, loadDashboard, loadPayments } = app();
    const btn = $("#btn-po-generate");
    btn.disabled = true;
    const oldTxt = btn.textContent;
    btn.textContent = "⏳ Membuat dokumen & menjadwalkan...";

    try {
      const payload = {
        vendor: $("#po-vendor").value,
        po_id: $("#po-number").value.trim(),
        po_date: $("#po-date").value,
        pickup_date: $("#po-pickup-date").value,
        driver_name: $("#po-driver").value.trim(),
        vehicle_no: $("#po-vehicle").value.trim(),
        warehouse: $("#po-warehouse").value,
        transport_mode: $("#po-transport").value.trim() || "SENDIRI",
        items: pState.items,
        source_photo_b64: pState.photoB64 || undefined,
        source_photo_name: pState.photoName || undefined,
        ocr_engine: pState.ocrEngineUsed,
        ocr_raw_text: pState.ocrRawText,
        update_catalog_prices: $("#po-update-catalog").checked,
      };
      const res = await api("/api/po-documents/generate", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      const card = $("#po-success-card");
      card.classList.remove("hidden");
      card.innerHTML = `
        <div class="card-head" style="margin-bottom:10px;">
          <div>
            <h2>✓ Dokumen PO Berhasil Dibuat &amp; Dijadwalkan!</h2>
            <p class="muted">Tersimpan di: <code class="mono">${esc(res.saved_path)}</code></p>
          </div>
          <a class="btn btn-primary" href="${esc(res.download_url)}" target="_blank">⬇ Unduh ${esc(res.file_name)}</a>
        </div>
        <div class="kv-grid">
          <div><div class="kv-label">Nomor PO</div><div class="kv-val mono">${esc(res.po_id)}</div></div>
          <div><div class="kv-label">Grand Total</div><div class="kv-val mono">${esc(res.grand_total_formatted)}</div></div>
          <div><div class="kv-label">Jadwal Pembayaran</div><div class="kv-val mono">${esc(res.payment.pay_day)}, ${esc(res.payment.pay_date)}</div></div>
          <div><div class="kv-label">Total Berat</div><div class="kv-val mono">${fmtNum(res.total_weight_kg)} Kg</div></div>
        </div>
        <div class="btn-group" style="margin-top:12px;">
          <button type="button" class="btn btn-secondary" data-jump="orders">Lihat di Daftar PO</button>
          <button type="button" class="btn btn-secondary" data-jump="calendar">Lihat di Kalender Bayar</button>
          <button type="button" class="btn btn-ghost" id="btn-po-new-after">📷 Buat PO Baru Lagi</button>
        </div>
      `;
      $("#btn-po-new-after").onclick = () => {
        card.classList.add("hidden");
        closeWorkbench();
      };
      card.scrollIntoView({ behavior: "smooth", block: "nearest" });

      toast(`PO ${res.po_id} berhasil dibuat & masuk jadwal bayar!`);
      await Promise.all([loadMeta(), loadDashboard(), loadPayments()]);
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = oldTxt;
    }
  }

  function closeWorkbench() {
    setWorkbenchMode(false);
    $("#photo-ocr-status").classList.add("hidden");
    pState.items = [];
    pState.photoB64 = "";
    pState.photoDataUrl = "";
  }

  // ------------------------------------------------------------------ Master Catalog UI (Compact + Paginated)
  async function loadCatalog() {
    const { api, toast } = app();
    try {
      const params = new URLSearchParams();
      if (pState.catalogVendor !== "all") params.set("vendor", pState.catalogVendor);
      if (pState.catalogQuery) params.set("q", pState.catalogQuery);
      const res = await api(`/api/catalog?${params.toString()}`);
      pState.catalogFiltered = res.products || [];
      pState.catalogPage = 1;
      renderCatalogPage();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function renderCatalogPage() {
    const { esc } = app();
    const list = pState.catalogFiltered || [];
    const total = list.length;
    const totalPages = Math.max(1, Math.ceil(total / CATALOG_PAGE_SIZE));
    pState.catalogPage = Math.min(Math.max(1, pState.catalogPage), totalPages);
    const start = (pState.catalogPage - 1) * CATALOG_PAGE_SIZE;
    const slice = list.slice(start, start + CATALOG_PAGE_SIZE);

    if ($("#catalog-count-label")) {
      $("#catalog-count-label").textContent = `${total} produk`;
    }
    const tbody = $("#catalog-tbody");
    if (!tbody) return;
    if (!slice.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:24px;">Tidak ada produk yang cocok.</td></tr>`;
      $("#catalog-pager").innerHTML = "";
      return;
    }

    tbody.innerHTML = slice.map((p) => {
      const dusTxt = p.kg_per_dus > 0 ? `${p.kg_per_dus} Kg/dus` : "Zak/Ton";
      const stock = (p.stock_info || "-").trim();
      const infoHtml = stock && stock !== "-"
        ? `<span class="stock-pill ${stock.includes("READY") ? "stock-ready" : stock.includes("KONFIRMASI") ? "stock-warn" : "stock-neutral"}">${esc(stock)}</span>`
        : `<span class="muted">—</span>`;
      const whHtml = p.warehouse && p.warehouse !== "ALL"
        ? `<div class="catalog-sub">${esc(p.warehouse)}</div>`
        : "";
      const aliases = p.aliases || [];
      const aliasHtml = aliases.slice(0, 3).map((a) => `<span class="alias-chip">${esc(a)}</span>`).join("") +
        (aliases.length > 3 ? `<span class="alias-chip">+${aliases.length - 3}</span>` : "");

      return `
        <tr>
          <td><span class="vendor-tag v-${esc(p.vendor)}">${esc(p.vendor)}</span></td>
          <td>
            <strong>${esc(p.po_display_name)}</strong>
            ${p.catalog_name !== p.po_display_name ? `<div class="catalog-sub">${esc(p.catalog_name)}</div>` : ""}
          </td>
          <td>
            <div>${esc(p.packaging || "—")}</div>
            <div class="catalog-sub">${esc(dusTxt)}</div>
          </td>
          <td class="num mono"><strong>${fmtIdr(p.price_per_kg)}</strong></td>
          <td>${infoHtml}${whHtml}</td>
          <td><div class="alias-chips">${aliasHtml}</div></td>
          <td class="right">
            <div class="action-inline">
              <button class="btn btn-secondary btn-sm btn-edit-prod" data-pid="${p.id}">Edit</button>
              <button class="icon-btn icon-btn-sm btn-del-prod" data-pid="${p.id}" title="Nonaktifkan">✕</button>
            </div>
          </td>
        </tr>`;
    }).join("");

    const pager = $("#catalog-pager");
    pager.innerHTML = `
      <span>Menampilkan ${start + 1}–${Math.min(start + CATALOG_PAGE_SIZE, total)} dari ${total} produk</span>
      <div class="btn-group">
        <button type="button" class="btn btn-secondary btn-sm" id="cat-prev" ${pState.catalogPage <= 1 ? "disabled" : ""}>← Sebelumnya</button>
        <span class="mono" style="align-self:center;padding:0 6px;">Hal ${pState.catalogPage} / ${totalPages}</span>
        <button type="button" class="btn btn-secondary btn-sm" id="cat-next" ${pState.catalogPage >= totalPages ? "disabled" : ""}>Berikutnya →</button>
      </div>`;
    $("#cat-prev").onclick = () => { pState.catalogPage--; renderCatalogPage(); };
    $("#cat-next").onclick = () => { pState.catalogPage++; renderCatalogPage(); };
  }

  function openProductModal(prod = null) {
    $("#modal-product-title").textContent = prod ? "Edit Produk Katalog" : "Tambah Produk Baru";
    $("#prod-id").value = prod ? prod.id : "";
    $("#prod-vendor").value = prod ? prod.vendor : "meroke";
    $("#prod-unit-mode").value = prod ? prod.unit_mode : "ton";
    $("#prod-catalog-name").value = prod ? prod.catalog_name : "";
    $("#prod-display-name").value = prod ? prod.po_display_name : "";
    $("#prod-packaging").value = prod ? prod.packaging : "";
    $("#prod-kg-per-dus").value = prod ? prod.kg_per_dus : 0;
    $("#prod-price").value = prod ? prod.price_per_kg : "";
    $("#prod-stock-info").value = prod ? prod.stock_info : "-";
    $("#prod-warehouse").value = prod ? prod.warehouse : "ALL";
    $("#prod-price-date").value = prod ? prod.price_date : "";
    $("#prod-aliases").value = prod ? (prod.aliases || []).join(", ") : "";
    $("#modal-product").classList.remove("hidden");
  }

  // ------------------------------------------------------------------ Event Bindings
  function bindEvents() {
    $("#btn-photo-camera").onclick = () => $("#photo-camera-input").click();
    $("#btn-photo-file").onclick = () => $("#photo-file-input").click();
    $("#btn-photo-change-top").onclick = () => $("#photo-file-input").click();
    $("#btn-photo-blank").onclick = () => openBlankForm();
    $("#btn-photo-rescan-top").onclick = () => runPhotoOCR();
    $("#btn-photo-back-upload").onclick = () => closeWorkbench();

    $("#photo-camera-input").onchange = (e) => { if (e.target.files[0]) handlePhotoFile(e.target.files[0]); e.target.value = ""; };
    $("#photo-file-input").onchange = (e) => { if (e.target.files[0]) handlePhotoFile(e.target.files[0]); e.target.value = ""; };

    const dz = $("#photo-dropzone");
    dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("dragover"); };
    dz.ondragleave = () => dz.classList.remove("dragover");
    dz.ondrop = (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      const f = Array.from(e.dataTransfer.files || []).find((x) => x.type.startsWith("image/"));
      if (f) handlePhotoFile(f);
    };

    window.addEventListener("paste", (e) => {
      if (app()?.getState()?.view !== "photo-po") return;
      const items = e.clipboardData?.items || [];
      for (const it of items) {
        if (it.type && it.type.startsWith("image/")) {
          const f = it.getAsFile();
          if (f) {
            e.preventDefault();
            app().toast("Gambar ditempel dari clipboard — memproses OCR...");
            handlePhotoFile(f);
            return;
          }
        }
      }
    });

    $("#btn-img-zoom-in").onclick = () => { pState.zoom = Math.min(3, +(pState.zoom + 0.25).toFixed(2)); applyImgTransform(); };
    $("#btn-img-zoom-out").onclick = () => { pState.zoom = Math.max(0.5, +(pState.zoom - 0.25).toFixed(2)); applyImgTransform(); };
    $("#btn-img-rotate").onclick = () => { pState.rotate = (pState.rotate + 90) % 360; applyImgTransform(); };
    $("#btn-img-reset").onclick = () => { pState.zoom = 1; pState.rotate = 0; applyImgTransform(); };

    $("#po-vendor").onchange = () => {
      applyVendorModeUI();
      renderItemsList();
      recalcTotals();
      updateSchedulePreview();
    };
    $("#po-date").onchange = () => {
      if ($("#po-vendor").value === "kertopaten") {
        $("#po-number").value = formatKertoId(pState.nextSeq, $("#po-date").value);
      } else {
        const dt = ($("#po-date").value || "").replace(/-/g, "");
        if (dt) $("#po-number").value = `MEROKE-${dt}`;
      }
    };
    $("#po-pickup-date").onchange = () => {
      updatePickupDayLabel();
      updateSchedulePreview();
    };
    $("#po-warehouse").onchange = () => {
      const wh = $("#po-warehouse").value === "SURABAYA" ? "SURABAYA" : "JAKARTA";
      const kspProd = pState.products.find((p) => p.vendor === "kertopaten" && p.catalog_name.startsWith("KSP") && p.warehouse === wh);
      if (kspProd) {
        let changed = false;
        pState.items.forEach((it, idx) => {
          if ((it.display_name || "").toUpperCase().includes("KSP")) {
            it.product_id = kspProd.id;
            it.unit_price = kspProd.price_per_kg;
            it.stock_info = kspProd.stock_info;
            recalcRow(idx);
            changed = true;
          }
        });
        if (changed) {
          renderItemsList();
          recalcTotals();
          app().toast(`Harga KSP otomatis disesuaikan ke gudang ${wh} (${fmtIdr(kspProd.price_per_kg)}).`);
        }
      }
    };

    $("#btn-po-add-item").onclick = () => {
      pState.items.push(makeEmptyItem($("#po-vendor").value));
      renderItemsList();
      recalcTotals();
    };
    $("#btn-po-reset").onclick = () => closeWorkbench();
    $("#btn-po-generate").onclick = () => generateFinalPO();

    // Line-items card delegation
    $("#po-items-list").addEventListener("change", (e) => {
      const card = e.target.closest(".po-item-card");
      if (!card) return;
      const idx = Number(card.dataset.idx);
      const it = pState.items[idx];
      if (!it) return;

      if (e.target.classList.contains("item-prod-sel")) {
        const pid = Number(e.target.value);
        const prod = pState.products.find((p) => p.id === pid);
        if (prod) {
          const isDusProduct =
            prod.unit_mode === "dus" ||
            (prod.vendor === "kertopaten" && /\b1\s*kg\b/i.test(`${prod.packaging || ""} ${prod.po_display_name || ""}`));
          it.product_id = prod.id;
          it.display_name = prod.po_display_name;
          it.packaging_label = prod.packaging;
          it.unit_price = prod.price_per_kg;
          it.stock_info = prod.stock_info;
          it.match_confidence = 1.0;
          if (isDusProduct) {
            it.unit_input = "dus";
            it.kg_per_dus = prod.kg_per_dus > 0 ? prod.kg_per_dus : (prod.vendor === "kertopaten" ? 20 : 12);
          } else {
            it.unit_input = "ton";
            it.kg_per_dus = 0;
          }
          renderItemsList();
          recalcRow(idx);
          renderWarnings();
        }
        return;
      }
      if (e.target.classList.contains("item-unit")) {
        it.unit_input = e.target.value;
        if (it.unit_input === "dus" && (!it.kg_per_dus || Number(it.kg_per_dus) <= 0)) {
          const prod = pState.products.find((p) => p.id === Number(it.product_id));
          it.kg_per_dus = prod?.kg_per_dus || ($("#po-vendor").value === "kertopaten" ? 20 : 12);
        }
        renderItemsList();
        recalcRow(idx);
      }
    });

    $("#po-items-list").addEventListener("input", (e) => {
      const card = e.target.closest(".po-item-card");
      if (!card) return;
      const idx = Number(card.dataset.idx);
      const it = pState.items[idx];
      if (!it) return;

      if (e.target.classList.contains("item-name-inp")) {
        it.display_name = e.target.value;
      } else if (e.target.classList.contains("item-qty")) {
        it.qty_input = e.target.value;
        recalcRow(idx);
      } else if (e.target.classList.contains("item-kpd")) {
        it.kg_per_dus = Number(e.target.value) || 0;
        recalcRow(idx);
      } else if (e.target.classList.contains("item-price")) {
        it.unit_price = e.target.value;
        recalcRow(idx);
      }
    });

    function moveItem(fromIdx, toIdx) {
      if (fromIdx === toIdx || fromIdx < 0 || toIdx < 0 || fromIdx >= pState.items.length || toIdx >= pState.items.length) return;
      const [moved] = pState.items.splice(fromIdx, 1);
      pState.items.splice(toIdx, 0, moved);
      renderItemsList();
      recalcTotals();
    }

    $("#po-items-list").addEventListener("click", (e) => {
      const card = e.target.closest(".po-item-card");
      if (!card) return;
      const idx = Number(card.dataset.idx);
      if (e.target.closest(".item-move-up")) {
        moveItem(idx, idx - 1);
        return;
      }
      if (e.target.closest(".item-move-down")) {
        moveItem(idx, idx + 1);
        return;
      }
      if (e.target.closest(".item-del")) {
        pState.items.splice(idx, 1);
        renderItemsList();
        recalcTotals();
        renderWarnings();
        return;
      }
      if (e.target.closest(".item-toggle-name")) {
        pState.items[idx]._editName = !pState.items[idx]._editName;
        renderItemsList();
      }
    });

    // Drag-and-drop reorder untuk daftar barang hasil scan
    let dragFromIdx = null;
    const clearDragMarkers = () => {
      $$("#po-items-list .po-item-card").forEach((el) => {
        el.classList.remove("is-dragging", "drag-over-top", "drag-over-bottom");
      });
    };
    $("#po-items-list").addEventListener("dragstart", (e) => {
      if (e.target.closest("input, select, textarea, button")) {
        e.preventDefault();
        return;
      }
      const card = e.target.closest(".po-item-card");
      if (!card) return;
      dragFromIdx = Number(card.dataset.idx);
      card.classList.add("is-dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(dragFromIdx));
    });
    $("#po-items-list").addEventListener("dragover", (e) => {
      if (dragFromIdx === null) return;
      const card = e.target.closest(".po-item-card");
      if (!card) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      const rect = card.getBoundingClientRect();
      const isTop = e.clientY < rect.top + rect.height / 2;
      $$("#po-items-list .po-item-card").forEach((el) => el.classList.remove("drag-over-top", "drag-over-bottom"));
      if (Number(card.dataset.idx) !== dragFromIdx) {
        card.classList.add(isTop ? "drag-over-top" : "drag-over-bottom");
      }
    });
    $("#po-items-list").addEventListener("drop", (e) => {
      if (dragFromIdx === null) return;
      const card = e.target.closest(".po-item-card");
      e.preventDefault();
      if (card) {
        const rect = card.getBoundingClientRect();
        const isTop = e.clientY < rect.top + rect.height / 2;
        let targetIdx = Number(card.dataset.idx);
        if (!isTop) targetIdx += 1;
        if (dragFromIdx < targetIdx) targetIdx -= 1;
        targetIdx = Math.max(0, Math.min(pState.items.length - 1, targetIdx));
        moveItem(dragFromIdx, targetIdx);
      }
      dragFromIdx = null;
      clearDragMarkers();
    });
    $("#po-items-list").addEventListener("dragend", () => {
      dragFromIdx = null;
      clearDragMarkers();
    });

    // Catalog filters & CRUD
    $("#catalog-vendor-pills").addEventListener("click", (e) => {
      const pill = e.target.closest(".pill");
      if (!pill) return;
      $$("#catalog-vendor-pills .pill").forEach((x) => x.classList.toggle("active", x === pill));
      pState.catalogVendor = pill.dataset.cvendor;
      loadCatalog();
    });
    $("#search-catalog").oninput = (e) => {
      pState.catalogQuery = e.target.value;
      loadCatalog();
    };
    $("#btn-catalog-add").onclick = () => openProductModal(null);
    $("#btn-catalog-import").onclick = () => $("#catalog-csv-input").click();
    $("#catalog-csv-input").onchange = async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      try {
        const txt = await f.text();
        const res = await app().api("/api/catalog/import-csv", {
          method: "POST",
          body: JSON.stringify({ csv_text: txt }),
        });
        app().toast(`Berhasil import ${res.imported} produk dari CSV!`);
        await Promise.all([loadCatalog(), loadMeta()]);
      } catch (err) {
        app().toast(err.message, true);
      }
      e.target.value = "";
    };

    $("#catalog-tbody").addEventListener("click", async (e) => {
      const editBtn = e.target.closest(".btn-edit-prod");
      if (editBtn) {
        const pid = Number(editBtn.dataset.pid);
        if (!pState.products.length) await loadMeta();
        const prod = pState.products.find((p) => p.id === pid);
        if (prod) openProductModal(prod);
        return;
      }
      const delBtn = e.target.closest(".btn-del-prod");
      if (delBtn) {
        if (!confirm("Nonaktifkan produk ini dari katalog?")) return;
        try {
          await app().api("/api/catalog/delete", {
            method: "POST",
            body: JSON.stringify({ id: Number(delBtn.dataset.pid) }),
          });
          app().toast("Produk dinonaktifkan.");
          await Promise.all([loadCatalog(), loadMeta()]);
        } catch (err) {
          app().toast(err.message, true);
        }
      }
    });

    $("#form-product").onsubmit = async (e) => {
      e.preventDefault();
      try {
        await app().api("/api/catalog", {
          method: "POST",
          body: JSON.stringify({
            id: $("#prod-id").value ? Number($("#prod-id").value) : undefined,
            vendor: $("#prod-vendor").value,
            unit_mode: $("#prod-unit-mode").value,
            catalog_name: $("#prod-catalog-name").value.trim(),
            po_display_name: $("#prod-display-name").value.trim(),
            packaging: $("#prod-packaging").value.trim(),
            kg_per_dus: Number($("#prod-kg-per-dus").value) || 0,
            price_per_kg: $("#prod-price").value,
            stock_info: $("#prod-stock-info").value.trim() || "-",
            warehouse: $("#prod-warehouse").value,
            price_date: $("#prod-price-date").value.trim(),
            aliases: $("#prod-aliases").value,
          }),
        });
        $("#modal-product").classList.add("hidden");
        app().toast("Produk katalog berhasil disimpan.");
        await Promise.all([loadCatalog(), loadMeta()]);
      } catch (err) {
        app().toast(err.message, true);
      }
    };
  }

  bindEvents();

  window.PhotoPO = {
    onOpen: () => loadMeta(),
    loadCatalog: () => { loadMeta(); loadCatalog(); },
  };
})();
