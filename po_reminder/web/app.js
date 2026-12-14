(() => {
  "use strict";

  const state = {
    view: "dashboard",
    dashboard: null,
    payments: [],
    settings: null,
    statusFilter: "all",
    vendorFilter: "all",
    searchQuery: "",
    calDate: new Date(),
  };

  const VIEW_TITLES = {
    dashboard: "Ringkasan Keuangan",
    "photo-po": "Buat PO dari Foto Catatan",
    calendar: "Kalender Pembayaran",
    orders: "Daftar Purchase Order",
    inbox: "Inbox & Review Manual",
    reports: "Laporan & Notifikasi",
    catalog: "Master Katalog Harga & Alias",
    settings: "Pengaturan & Audit Trail",
  };

  const MONTHS_ID = [
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
  ];

  // ------------------------------------------------------------------ Helpers
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  function toast(msg, isError = false) {
    const el = document.createElement("div");
    el.className = "toast" + (isError ? " error" : "");
    el.textContent = msg;
    $("#toast-container").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function statusBadge(p) {
    const map = {
      overdue: ["st-overdue", `Terlambat ${-p.days_left} hr`],
      due_today: ["st-due_today", "Jatuh Tempo Hari Ini"],
      due_soon: ["st-due_soon", `${p.days_left} hari lagi`],
      upcoming: ["st-upcoming", `${p.days_left} hari lagi`],
      paid: ["st-paid", "Lunas"],
    };
    const [cls, txt] = map[p.urgency] || ["st-upcoming", p.status];
    return `<span class="status-badge ${cls}">${esc(txt)}</span>`;
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || "");
        resolve(res.includes(",") ? res.split(",", 2)[1] : res);
      };
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
  }

  // ------------------------------------------------------------------ Navigation
  function switchView(name) {
    state.view = name;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
    $("#page-title").textContent = VIEW_TITLES[name] || name;
    $("#sidebar").classList.remove("open");
    if ($("#btn-goto-photo-po")) {
      $("#btn-goto-photo-po").classList.toggle("hidden", name === "photo-po");
    }

    if (name === "dashboard") loadDashboard();
    if (name === "photo-po" && window.PhotoPO) window.PhotoPO.onOpen();
    if (name === "calendar") loadPayments().then(renderCalendar);
    if (name === "orders") loadPayments();
    if (name === "inbox") loadReviewQueue();
    if (name === "catalog" && window.PhotoPO) window.PhotoPO.loadCatalog();
    if (name === "settings") { loadSettings(); loadAuditLogs(); }
  }

  // ------------------------------------------------------------------ Dashboard
  async function loadDashboard() {
    try {
      const d = await api("/api/dashboard");
      state.dashboard = d;
      $("#today-label").textContent = d.today_label;
      if (d.today) {
        const [y, m] = d.today.split("-").map(Number);
        if (!state._calInit) {
          state.calDate = new Date(y, m - 1, 1);
          state._calInit = true;
        }
      }

      // Sidebar badges & health
      const ovB = $("#nav-overdue-badge");
      ovB.textContent = d.kpi.overdue_count;
      ovB.classList.toggle("hidden", d.kpi.overdue_count === 0);

      const rvB = $("#nav-review-badge");
      rvB.textContent = d.kpi.review_count;
      rvB.classList.toggle("hidden", d.kpi.review_count === 0);

      $("#sidebar-health").innerHTML =
        `<div><strong>Kanal Aktif:</strong> ${esc(d.health.notifiers.join(", ") || "-")}</div>` +
        `<div>LibreOffice: ${d.health.libreoffice ? "✓ Siap" : "✕ Tidak ada"} &bull; PDF: ${d.health.pdftotext ? "✓" : "○"}</div>`;

      $("#chip-max-per-day").textContent = `Maks ${d.health.max_per_day} PO/hari`;

      // KPI Cards
      $("#kpi-grid").innerHTML = `
        <div class="kpi-card ${d.kpi.overdue_count ? "kpi-danger" : ""}">
          <div class="kpi-label">Terlambat (Overdue)</div>
          <div class="kpi-value">${esc(d.kpi.overdue_formatted)}</div>
          <div class="kpi-sub">${d.kpi.overdue_count} PO melewati jadwal bayar</div>
        </div>
        <div class="kpi-card ${d.kpi.due_7d_count ? "kpi-warn" : ""}">
          <div class="kpi-label">Jatuh Tempo 7 Hari</div>
          <div class="kpi-value">${esc(d.kpi.due_7d_formatted)}</div>
          <div class="kpi-sub">${d.kpi.due_7d_count} PO (${d.kpi.due_today_count} hari ini)</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Kewajiban Bulan Ini</div>
          <div class="kpi-value">${esc(d.kpi.month_formatted)}</div>
          <div class="kpi-sub">${d.kpi.month_count} PO terjadwal bulan ini</div>
        </div>
        <div class="kpi-card kpi-emerald">
          <div class="kpi-label">Sudah Lunas &amp; Review</div>
          <div class="kpi-value">${esc(d.kpi.paid_formatted)}</div>
          <div class="kpi-sub">${d.kpi.paid_count} lunas &bull; ${d.kpi.review_count} perlu review</div>
        </div>
      `;

      // Cashflow 30d Bar Chart
      const maxVal = Math.max(...d.cashflow_30d.map((x) => x.total), 1);
      $("#cashflow-chart").innerHTML = `<div class="bar-chart">${
        d.cashflow_30d.map((b, idx) => {
          const pct = b.total > 0 ? Math.max(8, Math.round((b.total / maxVal) * 100)) : 0;
          const lbl = idx % 5 === 0 ? b.label : "";
          const tip = `${b.date}: ${b.formatted} (${b.count} PO)`;
          return `<div class="bar-col" title="${esc(tip)}">
            <div class="bar-fill ${b.total === 0 ? "empty" : ""}" style="height:${pct}%"></div>
            ${lbl ? `<span class="bar-lbl">${esc(lbl)}</span>` : ""}
          </div>`;
        }).join("")
      }</div>`;

      // Vendor Summary
      const vMax = Math.max(...d.vendors_summary.map((v) => v.scheduled_total + v.paid_total), 1);
      $("#vendor-summary-list").innerHTML = d.vendors_summary.length
        ? d.vendors_summary.map((v) => {
            const pct = Math.round((v.scheduled_total / vMax) * 100);
            return `<div>
              <div class="vendor-row-top">
                <span>${esc(v.vendor.toUpperCase())}</span>
                <span class="mono">${esc(v.scheduled_formatted)}</span>
              </div>
              <div class="vendor-bar-track"><div class="vendor-bar-fill" style="width:${pct}%"></div></div>
              <div class="muted">${v.scheduled_count} aktif &bull; ${v.paid_count} lunas (${esc(v.paid_formatted)})</div>
            </div>`;
          }).join("")
        : `<p class="muted">Belum ada data PO tersimpan.</p>`;

      // Urgent Table
      $("#urgent-tbody").innerHTML = d.urgent.length
        ? d.urgent.map((p) => `
          <tr>
            <td><strong>${esc(p.vendor.toUpperCase())}</strong></td>
            <td class="mono">${esc(p.po_id)}</td>
            <td class="mono">${esc(p.pay_day)}, ${esc(p.pay_date)}</td>
            <td class="num">${esc(p.total_formatted)}</td>
            <td>${statusBadge(p)}${settlementPill(p)}</td>
            <td class="right">
              <button class="btn btn-ghost btn-sm" data-detail="${esc(p.po_id)}">Detail</button>
              <button class="btn btn-success btn-sm" data-pay="${esc(p.po_id)}">Lunas</button>
            </td>
          </tr>`).join("")
        : `<tr><td colspan="6" class="muted" style="text-align:center;padding:24px;">Tidak ada pembayaran terjadwal saat ini.</td></tr>`;
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ------------------------------------------------------------------ Orders Ledger
  async function loadPayments() {
    try {
      const qs = new URLSearchParams();
      if (state.statusFilter !== "all") qs.set("status", state.statusFilter);
      if (state.vendorFilter !== "all") qs.set("vendor", state.vendorFilter);
      if (state.searchQuery) qs.set("q", state.searchQuery);
      const data = await api(`/api/payments?${qs.toString()}`);
      state.payments = data.payments;
      renderOrdersTable();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function renderOrdersTable() {
    const tbody = $("#orders-tbody");
    if (!state.payments.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center;padding:28px;">Tidak ada PO yang cocok dengan filter.</td></tr>`;
      return;
    }
    tbody.innerHTML = state.payments.map((p) => `
      <tr>
        <td><strong>${esc(p.vendor.toUpperCase())}</strong></td>
        <td class="mono">${esc(p.po_id)}</td>
        <td class="mono">${esc(p.pickup_date)}</td>
        <td class="mono"><strong>${esc(p.pay_date)}</strong> <span class="muted">(${esc(p.pay_day)})</span></td>
        <td class="num"><strong>${esc(p.total_formatted)}</strong></td>
        <td>${statusBadge(p)}${settlementPill(p)}</td>
        <td class="muted">${esc((p.adjustments || []).join("; ") || "-")}</td>
        <td class="right" style="white-space:nowrap;">
          <button class="btn btn-ghost btn-sm" data-detail="${esc(p.po_id)}">Detail</button>
          ${p.status === "scheduled"
            ? `<button class="btn btn-success btn-sm" data-pay="${esc(p.po_id)}">Lunas</button>`
            : `<button class="btn btn-secondary btn-sm" data-unpay="${esc(p.po_id)}">Batal Lunas</button>`}
        </td>
      </tr>`).join("");
  }

  // ------------------------------------------------------------------ Calendar
  function renderCalendar() {
    const dt = state.calDate;
    const year = dt.getFullYear();
    const month = dt.getMonth();
    $("#cal-month-title").textContent = `${MONTHS_ID[month]} ${year}`;

    const firstDay = new Date(year, month, 1);
    const startOffset = (firstDay.getDay() + 6) % 7; // Monday = 0
    const startDate = new Date(year, month, 1 - startOffset);
    const todayIso = state.dashboard?.today || new Date().toISOString().slice(0, 10);

    const byDate = {};
    for (const p of state.payments) {
      (byDate[p.pay_date] ||= []).push(p);
    }

    const cells = [];
    for (let i = 0; i < 42; i++) {
      const cur = new Date(startDate.getFullYear(), startDate.getMonth(), startDate.getDate() + i);
      const iso = `${cur.getFullYear()}-${String(cur.getMonth() + 1).padStart(2, "0")}-${String(cur.getDate()).padStart(2, "0")}`;
      const isOther = cur.getMonth() !== month;
      const isToday = iso === todayIso;
      const isWeekend = cur.getDay() === 0 || cur.getDay() === 6;
      const items = byDate[iso] || [];
      cells.push(`
        <div class="cal-cell ${isOther ? "other-month" : ""} ${isToday ? "is-today" : ""} ${isWeekend ? "is-weekend" : ""}">
          <div class="cal-day-num">${cur.getDate()}</div>
          ${items.map((p) => `
            <div class="cal-po-chip st-${esc(p.urgency)}" data-detail="${esc(p.po_id)}"
                 title="${esc(p.vendor.toUpperCase())} ${esc(p.po_id)} — ${esc(p.total_formatted)}">
              <strong>${esc(p.vendor.slice(0, 4).toUpperCase())}</strong> ${esc(p.total_formatted)}
            </div>`).join("")}
        </div>`);
    }
    $("#calendar-grid").innerHTML = cells.join("");
  }

  // ------------------------------------------------------------------ Detail Drawer
  async function openDetail(poId) {
    try {
      const d = await api(`/api/payments/detail?po_id=${encodeURIComponent(poId)}`);
      const p = d.payment;
      $("#drawer-vendor").textContent = p.vendor.toUpperCase();
      $("#drawer-po-id").textContent = p.po_id;

      const photoAtt = d.attachments.find((a) => a.kind === "po_photo");
      const poDoc = d.po_document;
      const poDocHtml = poDoc ? `
        <div>
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <strong>Rincian Item PO (${poDoc.items.length} baris)</strong>
            <a class="btn btn-primary btn-sm" href="/api/po-documents/${poDoc.id}/download" target="_blank">⬇ Unduh ${esc(poDoc.generated_file_name)}</a>
          </div>
          <div style="margin-top:6px;font-size:12px;">
            ${poDoc.items.map((it) => `
              <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border);">
                <span>${esc(it.display_name)} <span class="muted">(${esc(it.qty_input)} ${esc(it.unit_input)} / ${esc(it.total_kg)} kg)</span></span>
                <span class="mono">Rp ${Number(it.subtotal).toLocaleString("id-ID")}</span>
              </div>`).join("")}
          </div>
          ${photoAtt ? `<a href="/api/attachments/${photoAtt.id}?inline=1" target="_blank" title="Buka foto penuh"><img class="drawer-photo-thumb" src="/api/attachments/${photoAtt.id}?inline=1" alt="Foto Catatan PO" /></a>` : ""}
        </div>` : "";

      const attHtml = d.attachments.length
        ? d.attachments.map((a) => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid var(--border);">
              <span>📎 ${esc(a.file_name)} <span class="muted">(${esc(a.kind)})</span></span>
              <a class="btn btn-ghost btn-sm" href="/api/attachments/${a.id}" target="_blank">Unduh</a>
            </div>`).join("")
        : `<p class="muted">Belum ada lampiran bukti transfer.</p>`;

      const remHtml = d.reminders.length
        ? d.reminders.map((r) => `
            <div class="audit-row">
              <div class="audit-row-top"><span>${esc(r.kind)} &bull; ${esc(r.channel)}</span><span>${esc(r.status)}</span></div>
              <div class="audit-meta">${esc(r.sent_at)}${r.error_message ? " — " + esc(r.error_message) : ""}</div>
            </div>`).join("")
        : `<p class="muted">Belum ada pengingat yang dikirim untuk PO ini.</p>`;

      $("#drawer-body").innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          ${statusBadge(p)}
          <span class="mono" style="font-size:19px;font-weight:700;color:var(--ink-primary);">${esc(p.total_formatted)}</span>
        </div>

        <div class="kv-grid">
          <div><div class="kv-label">Tgl Pengambilan</div><div class="kv-val mono">${esc(p.pickup_date)}</div></div>
          <div><div class="kv-label">Tenggat Awal</div><div class="kv-val mono">${esc(p.raw_due)}</div></div>
          <div><div class="kv-label">Jadwal Bayar</div><div class="kv-val mono">${esc(p.pay_day)}, ${esc(p.pay_date)}</div></div>
          <div><div class="kv-label">File Sumber</div><div class="kv-val">${esc(p.source_file || "-")}</div></div>
          ${p.paid_at ? `<div><div class="kv-label">Tgl Lunas</div><div class="kv-val mono">${esc(p.paid_at.slice(0, 10))}</div></div>` : ""}
          ${p.payment_ref ? `<div><div class="kv-label">Ref. Transfer</div><div class="kv-val mono">${esc(p.payment_ref)}</div></div>` : ""}
          ${p.payment_method ? `<div><div class="kv-label">Metode Bayar</div><div class="kv-val">${esc(p.payment_method)}</div></div>` : ""}
          ${p.notes ? `<div style="grid-column:1/-1;"><div class="kv-label">Catatan</div><div class="kv-val">${esc(p.notes)}</div></div>` : ""}
        </div>

        <div class="btn-group">
          ${p.status === "scheduled"
            ? `<button class="btn btn-success" data-pay="${esc(p.po_id)}">✓ Tandai Lunas</button>
               <button class="btn btn-secondary" data-reschedule="${esc(p.po_id)}">📅 Ubah Jadwal</button>`
            : `<button class="btn btn-secondary" data-unpay="${esc(p.po_id)}">Batalkan Lunas</button>`}
          <button class="btn btn-danger" data-cancel="${esc(p.po_id)}">Hapus PO</button>
        </div>

        ${poDocHtml}
        ${renderSettlementDrawerCard(p, d.settlement)}

        <div>
          <strong>Riwayat Penyesuaian Tanggal</strong>
          <ul style="margin:6px 0 0;padding-left:18px;font-size:13px;">
            ${(p.adjustments.length ? p.adjustments : ["Tidak ada penyesuaian (tepat jatuh tempo)."]).map((a) => `<li>${esc(a)}</li>`).join("")}
          </ul>
        </div>

        <div>
          <strong>Lampiran &amp; Bukti Pelunasan</strong>
          <div style="margin-top:6px;">${attHtml}</div>
        </div>

        <div>
          <strong>Log Pengiriman Pengingat</strong>
          <div class="audit-list" style="margin-top:6px;max-height:200px;">${remHtml}</div>
        </div>
      `;

      $("#drawer-backdrop").classList.remove("hidden");
      $("#detail-drawer").classList.remove("hidden");
    } catch (err) {
      toast(err.message, true);
    }
  }

  function closeDrawer() {
    $("#drawer-backdrop").classList.add("hidden");
    $("#detail-drawer").classList.add("hidden");
  }

  // ------------------------------------------------------------------ Modals
  function openPaidModal(poId) {
    const p = state.payments.find((x) => x.po_id === poId) || state.dashboard?.urgent?.find((x) => x.po_id === poId);
    $("#paid-po-id").value = poId;
    $("#paid-date").value = state.dashboard?.today || new Date().toISOString().slice(0, 10);
    $("#paid-method").value = "";
    $("#paid-ref").value = "";
    $("#paid-notes").value = "";
    $("#paid-proof").value = "";
    $("#paid-summary").innerHTML = p
      ? `<strong>${esc(p.vendor.toUpperCase())}</strong> &bull; PO <span class="mono">${esc(p.po_id)}</span> &bull; <strong class="mono">${esc(p.total_formatted)}</strong>`
      : `PO <span class="mono">${esc(poId)}</span>`;
    $("#modal-paid").classList.remove("hidden");
  }

  function openRescheduleModal(poId) {
    const p = state.payments.find((x) => x.po_id === poId) || state.dashboard?.urgent?.find((x) => x.po_id === poId);
    $("#resched-po-id").value = poId;
    $("#resched-date").value = p?.pay_date || "";
    $("#resched-reason").value = "";
    $("#resched-summary").innerHTML = `Mengubah jadwal PO <strong class="mono">${esc(poId)}</strong> (saat ini: <span class="mono">${esc(p?.pay_date || "-")}</span>)`;
    $("#modal-reschedule").classList.remove("hidden");
  }

  // ------------------------------------------------------------------ Inbox & HITL Review
  async function loadReviewQueue() {
    try {
      const data = await api("/api/review?status=pending");
      const wrap = $("#review-container");
      if (!data.items.length) {
        wrap.innerHTML = `<p class="muted" style="padding:12px 0;">Tidak ada dokumen yang menunggu verifikasi manual. Semua PO bersih!</p>`;
        return;
      }
      const vendors = Object.keys(state.settings?.vendors || { kertopaten: {}, meroke: {} });
      wrap.innerHTML = data.items.map((it) => {
        const ex = it.extracted || {};
        return `
          <div class="review-item" data-review-id="${it.id}">
            <div>
              <div style="font-weight:700;margin-bottom:6px;">📄 ${esc(it.file_name)}</div>
              <div class="review-err">✕ ${esc(it.error_message)}</div>
              <div class="review-raw">${esc(it.raw_text || "(Teks dokumen tidak tersedia — mungkin file rusak atau butuh LibreOffice)")}</div>
            </div>
            <form class="form-stack review-form" data-id="${it.id}">
              <input type="hidden" name="source_file" value="${esc(it.file_name)}" />
              <div class="form-row">
                <label>Vendor
                  <select name="vendor" class="input" required>
                    ${vendors.map((v) => `<option value="${esc(v)}" ${ex.vendor === v ? "selected" : ""}>${esc(v.toUpperCase())}</option>`).join("")}
                  </select>
                </label>
                <label>No. PO
                  <input name="po_id" class="input mono" value="${esc(ex.po_id || "")}" placeholder="46/TM/X/2026" required />
                </label>
              </div>
              <div class="form-row">
                <label>Tgl Ambil
                  <input type="date" name="pickup_date" class="input" value="${esc(ex.pickup_date || "")}" required />
                </label>
                <label>Total (Rp)
                  <input type="number" name="total" class="input mono" value="${esc(ex.total || "")}" placeholder="205675000" required />
                </label>
              </div>
              <div class="form-actions">
                <button type="button" class="btn btn-secondary btn-dismiss-review" data-id="${it.id}">Abaikan</button>
                <button type="submit" class="btn btn-primary">✓ Simpan &amp; Jadwalkan</button>
              </div>
            </form>
          </div>`;
      }).join("");
    } catch (err) {
      toast(err.message, true);
    }
  }

  function showIngestFeedback(res) {
    const box = $("#ingest-feedback");
    box.classList.remove("hidden");
    box.innerHTML = `
      <strong>Hasil Ingest:</strong>
      ${res.scheduled.length} dijadwalkan &bull;
      ${res.unchanged.length} tidak berubah &bull;
      ${res.warnings.length} peringatan &bull;
      ${res.failed.length} gagal
      ${res.failed.length ? `<div style="margin-top:6px;color:var(--accent-danger);">${res.failed.map((f) => `• ${esc(f.file)}: ${esc(f.error)}`).join("<br>")}</div>` : ""}
    `;
  }

  async function handleFilesUpload(fileList) {
    const files = [];
    for (const f of fileList) {
      files.push({ name: f.name, content_b64: await fileToBase64(f) });
    }
    if (!files.length) return;
    try {
      toast(`Memproses ${files.length} file...`);
      const res = await api("/api/ingest/upload", { method: "POST", body: JSON.stringify({ files }) });
      showIngestFeedback(res);
      toast(`Selesai: ${res.scheduled.length} PO baru dijadwalkan.`);
      loadDashboard();
      loadReviewQueue();
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ------------------------------------------------------------------ Settings & Audit
  async function loadSettings() {
    try {
      const s = await api("/api/settings");
      state.settings = s;

      // Populate vendor selects across the app
      const vKeys = Object.keys(s.vendors || {});
      $("#filter-vendor").innerHTML = `<option value="all">Semua Vendor</option>` +
        vKeys.map((v) => `<option value="${esc(v)}">${esc(v.toUpperCase())}</option>`).join("");
      $("#manual-vendor").innerHTML = vKeys.map((v) => `<option value="${esc(v)}">${esc(v.toUpperCase())}</option>`).join("");

      $("#cfg-max-per-day").value = s.schedule?.max_per_day ?? 1;
      $("#cfg-lead-days").value = (s.reminders?.lead_days || [7, 3, 1, 0]).join(", ");
      $("#cfg-holidays").value = (s.schedule?.holidays || []).join("\n");

      const wrap = $("#vendors-fields");
      wrap.innerHTML = "";
      for (const [k, v] of Object.entries(s.vendors || {})) {
        appendVendorRow(k, v.payment_days, (v.keywords || []).join(", "));
      }

      const pg = s.po_generator || {};
      if ($("#cfg-ocr-engine")) {
        $("#cfg-ocr-engine").value = pg.ocr_engine || "auto";
        $("#cfg-po-output-dir").value = pg.output_dir || "generated_po";
        if ($("#cfg-meroke-output-dir")) $("#cfg-meroke-output-dir").value = pg.meroke_output_dir || "D:/PO/{year}/Meroke/Generate";
        if ($("#cfg-kertopaten-output-dir")) $("#cfg-kertopaten-output-dir").value = pg.kertopaten_output_dir || "D:/PO/{year}/Generate";
        $("#cfg-po-driver").value = pg.default_driver || "Surya";
        $("#cfg-po-vehicle").value = pg.default_vehicle || "D-8401-ED";
      }
      const st = s.settlement || {};
      if ($("#cfg-settlement-lead-days")) {
        $("#cfg-settlement-enabled").checked = st.enabled !== false;
        const ld = Number(st.lead_days ?? 3);
        $("#cfg-settlement-lead-days").value = ld;
        $("#cfg-settlement-output-dir").value = st.output_dir || "D:/PO/{year}/Generate Pelunasan";
        syncSettlementPresetButtons(ld);
      }
      if ($("#ocr-engines-status") && s.ocr_engines) {
        $("#ocr-engines-status").innerHTML = Object.entries(s.ocr_engines).map(([id, info]) => `
          <div class="ocr-status-item">
            <div><strong>${info.ready ? "✓" : "○"} ${esc(id)}</strong> <span class="muted">(${esc(info.cost)})</span></div>
            <div class="muted">${esc(info.note)}</div>
          </div>`).join("");
      }
    } catch (err) {
      toast(err.message, true);
    }
  }

  function appendVendorRow(name = "", days = 30, keywords = "") {
    const row = document.createElement("div");
    row.className = "vendor-edit-row";
    row.innerHTML = `
      <input class="input v-name" placeholder="nama_vendor" value="${esc(name)}" required />
      <input type="number" min="1" class="input mono v-days" placeholder="Hari" value="${esc(days)}" required />
      <input class="input v-kw" placeholder="kata kunci, pisah koma" value="${esc(keywords)}" required />
      <button type="button" class="icon-btn v-del" title="Hapus">✕</button>
    `;
    row.querySelector(".v-del").onclick = () => row.remove();
    $("#vendors-fields").appendChild(row);
  }

  async function loadAuditLogs() {
    try {
      const d = await api("/api/audit?limit=60");
      $("#audit-list").innerHTML = d.logs.length
        ? d.logs.map((a) => `
          <div class="audit-row">
            <div class="audit-row-top">
              <span>${esc(a.action)} &bull; <span class="mono">${esc(a.entity_id)}</span></span>
              <span class="audit-meta">${esc(a.actor)}</span>
            </div>
            <div class="audit-meta">${esc(a.created_at)} &bull; ${esc(JSON.stringify(a.payload))}</div>
          </div>`).join("")
        : `<p class="muted">Belum ada catatan aktivitas.</p>`;
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ------------------------------------------------------------------ Global Events
  document.addEventListener("click", async (e) => {
    const nav = e.target.closest(".nav-item");
    if (nav) return switchView(nav.dataset.view);

    const jump = e.target.closest("[data-jump]");
    if (jump) return switchView(jump.dataset.jump);

    const detail = e.target.closest("[data-detail]");
    if (detail) return openDetail(detail.dataset.detail);

    const pay = e.target.closest("[data-pay]");
    if (pay) return openPaidModal(pay.dataset.pay);

    const resched = e.target.closest("[data-reschedule]");
    if (resched) return openRescheduleModal(resched.dataset.reschedule);

    const openStl = e.target.closest("[data-open-settlement]");
    if (openStl) return openSettlementModal(openStl.dataset.openSettlement);

    const unpay = e.target.closest("[data-unpay]");
    if (unpay) {
      if (!confirm(`Batalkan status lunas untuk PO ${unpay.dataset.unpay}?`)) return;
      try {
        await api("/api/payments/mark-unpaid", { method: "POST", body: JSON.stringify({ po_id: unpay.dataset.unpay }) });
        toast("Status lunas dibatalkan.");
        closeDrawer();
        loadDashboard();
        loadPayments();
      } catch (err) { toast(err.message, true); }
      return;
    }

    const cancel = e.target.closest("[data-cancel]");
    if (cancel) {
      if (!confirm(`Hapus permanen PO ${cancel.dataset.cancel} dari jadwal?`)) return;
      try {
        await api("/api/payments/cancel", { method: "POST", body: JSON.stringify({ po_id: cancel.dataset.cancel }) });
        toast("PO dihapus dari jadwal.");
        closeDrawer();
        loadDashboard();
        loadPayments();
      } catch (err) { toast(err.message, true); }
      return;
    }

    const closeModal = e.target.closest(".modal-close");
    if (closeModal) {
      $(`#${closeModal.dataset.close}`).classList.add("hidden");
      return;
    }

    const dismissRev = e.target.closest(".btn-dismiss-review");
    if (dismissRev) {
      try {
        await api("/api/review/resolve", {
          method: "POST",
          body: JSON.stringify({ id: Number(dismissRev.dataset.id), action: "dismiss" }),
        });
        toast("Item review diabaikan.");
        loadReviewQueue();
        loadDashboard();
      } catch (err) { toast(err.message, true); }
    }
  });

  // Specific bindings
  $("#btn-menu").onclick = () => $("#sidebar").classList.toggle("open");
  $("#drawer-close").onclick = closeDrawer;
  $("#drawer-backdrop").onclick = closeDrawer;
  $("#btn-open-manual").onclick = () => {
    $("#manual-pickup").value = state.dashboard?.today || new Date().toISOString().slice(0, 10);
    $("#modal-manual").classList.remove("hidden");
  };

  async function triggerScan(includeOld = false) {
    try {
      toast("Memindai folder inbox...");
      const res = await api("/api/ingest/scan", { method: "POST", body: JSON.stringify({ include_old: includeOld }) });
      showIngestFeedback(res);
      toast(`Scan selesai: ${res.scheduled.length} baru, ${res.failed.length} gagal.`);
      loadDashboard();
      if (state.view === "orders") loadPayments();
      if (state.view === "inbox") loadReviewQueue();
    } catch (err) { toast(err.message, true); }
  }
  $("#btn-quick-scan").onclick = () => triggerScan(false);
  $("#btn-scan-inbox").onclick = () => triggerScan(false);
  $("#btn-scan-all").onclick = () => triggerScan(true);

  // Filters
  $("#status-pills").addEventListener("click", (e) => {
    const btn = e.target.closest(".pill");
    if (!btn) return;
    $$(".pill", $("#status-pills")).forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    state.statusFilter = btn.dataset.status;
    loadPayments();
  });
  $("#filter-vendor").onchange = (e) => { state.vendorFilter = e.target.value; loadPayments(); };
  let searchTimer;
  $("#search-orders").oninput = (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.searchQuery = e.target.value; loadPayments(); }, 200);
  };

  // Calendar controls
  $("#cal-prev").onclick = () => { state.calDate = new Date(state.calDate.getFullYear(), state.calDate.getMonth() - 1, 1); renderCalendar(); };
  $("#cal-next").onclick = () => { state.calDate = new Date(state.calDate.getFullYear(), state.calDate.getMonth() + 1, 1); renderCalendar(); };
  $("#cal-today").onclick = () => {
    const [y, m] = (state.dashboard?.today || new Date().toISOString().slice(0, 10)).split("-").map(Number);
    state.calDate = new Date(y, m - 1, 1);
    renderCalendar();
  };

  // Dropzone
  const dz = $("#dropzone");
  const fi = $("#file-input");
  dz.onclick = () => fi.click();
  fi.onchange = (e) => handleFilesUpload(e.target.files);
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("dragover"); };
  dz.ondragleave = () => dz.classList.remove("dragover");
  dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove("dragover"); handleFilesUpload(e.dataTransfer.files); };

  // Forms
  $("#form-paid").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const payload = {
        po_id: $("#paid-po-id").value,
        paid_at: $("#paid-date").value + "T09:00:00",
        payment_method: $("#paid-method").value,
        payment_ref: $("#paid-ref").value,
        notes: $("#paid-notes").value,
      };
      const file = $("#paid-proof").files[0];
      if (file) {
        payload.proof_file_name = file.name;
        payload.proof_file_b64 = await fileToBase64(file);
      }
      await api("/api/payments/mark-paid", { method: "POST", body: JSON.stringify(payload) });
      $("#modal-paid").classList.add("hidden");
      closeDrawer();
      toast("PO berhasil ditandai LUNAS.");
      loadDashboard();
      loadPayments();
    } catch (err) { toast(err.message, true); }
  };

  $("#form-reschedule").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api("/api/payments/reschedule", {
        method: "POST",
        body: JSON.stringify({
          po_id: $("#resched-po-id").value,
          pay_date: $("#resched-date").value,
          reason: $("#resched-reason").value,
        }),
      });
      $("#modal-reschedule").classList.add("hidden");
      closeDrawer();
      toast("Tanggal bayar diperbarui.");
      loadDashboard();
      loadPayments().then(() => { if (state.view === "calendar") renderCalendar(); });
    } catch (err) { toast(err.message, true); }
  };

  $("#form-manual").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api("/api/payments/manual", {
        method: "POST",
        body: JSON.stringify({
          vendor: $("#manual-vendor").value,
          po_id: $("#manual-po-id").value,
          pickup_date: $("#manual-pickup").value,
          total: $("#manual-total").value,
        }),
      });
      $("#modal-manual").classList.add("hidden");
      e.target.reset();
      toast("PO berhasil dijadwalkan.");
      loadDashboard();
      loadPayments();
    } catch (err) { toast(err.message, true); }
  };

  // HITL Review submit delegation
  $("#review-container").addEventListener("submit", async (e) => {
    const form = e.target.closest(".review-form");
    if (!form) return;
    e.preventDefault();
    const fd = new FormData(form);
    try {
      await api("/api/review/resolve", {
        method: "POST",
        body: JSON.stringify({
          id: Number(form.dataset.id),
          action: "approve",
          vendor: fd.get("vendor"),
          po_id: fd.get("po_id"),
          pickup_date: fd.get("pickup_date"),
          total: fd.get("total"),
          source_file: fd.get("source_file"),
        }),
      });
      toast("PO berhasil diverifikasi & dijadwalkan!");
      loadReviewQueue();
      loadDashboard();
    } catch (err) { toast(err.message, true); }
  });

  // Reports & Reminders
  async function runRem(send) {
    if (send && !confirm("Kirim pengingat sungguhan ke seluruh kanal notifikasi aktif?")) return;
    try {
      const res = await api("/api/reminders/run", { method: "POST", body: JSON.stringify({ send }) });
      if (res.count === 0) {
        toast("Tidak ada pengingat yang jatuh tempo hari ini.");
        $("#email-preview-card").classList.add("hidden");
        return;
      }
      $("#email-preview-card").classList.remove("hidden");
      $("#preview-subject").textContent = res.subject;
      $("#preview-meta").textContent = send
        ? `Terkirim via: ${res.sent_channels.join(", ") || "-"} | Gagal: ${res.failed_channels.join(", ") || "-"}`
        : `Mode Dry-Run (${res.count} PO jatuh tempo — belum dikirim)`;
      $("#email-preview-frame").srcdoc = res.preview_html || `<pre>${esc(res.preview_text)}</pre>`;
      toast(send ? "Pengingat diproses." : "Pratinjau pengingat dimuat.");
    } catch (err) { toast(err.message, true); }
  }
  $("#btn-remind-dry").onclick = () => runRem(false);
  $("#btn-remind-send").onclick = () => runRem(true);

  $("#btn-test-notifier").onclick = async () => {
    try {
      const res = await api("/api/reminders/test", { method: "POST", body: "{}" });
      const box = $("#notifier-test-result");
      box.classList.remove("hidden");
      box.innerHTML = res.results.map((r) =>
        `<div>${r.ok ? "✓" : "✕"} <strong>${esc(r.channel)}</strong>: ${r.ok ? "Berhasil" : esc(r.error)}</div>`
      ).join("");
    } catch (err) { toast(err.message, true); }
  };

  $("#btn-backup-db").onclick = async () => {
    try {
      const res = await api("/api/backup", { method: "POST", body: "{}" });
      toast(`Backup tersimpan: ${res.file}`);
    } catch (err) { toast(err.message, true); }
  };

  // Settings form
  $("#btn-add-vendor").onclick = () => appendVendorRow();
  $("#settings-form").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const vendors = {};
      $$(".vendor-edit-row", $("#vendors-fields")).forEach((row) => {
        const name = row.querySelector(".v-name").value.trim().toLowerCase();
        const days = Number(row.querySelector(".v-days").value);
        const kws = row.querySelector(".v-kw").value.split(",").map((s) => s.trim()).filter(Boolean);
        if (name) vendors[name] = { payment_days: days, keywords: kws };
      });
      const holidays = $("#cfg-holidays").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      const lead_days = $("#cfg-lead-days").value.split(",").map((s) => Number(s.trim())).filter((n) => !Number.isNaN(n));
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({
          vendors,
          schedule: { max_per_day: Number($("#cfg-max-per-day").value), holidays },
          reminders: { lead_days },
          po_generator: $("#cfg-ocr-engine") ? {
            ocr_engine: $("#cfg-ocr-engine").value,
            output_dir: $("#cfg-po-output-dir").value.trim() || "generated_po",
            meroke_output_dir: $("#cfg-meroke-output-dir")?.value.trim() || "D:/PO/{year}/Meroke/Generate",
            kertopaten_output_dir: $("#cfg-kertopaten-output-dir")?.value.trim() || "D:/PO/{year}/Generate",
            default_driver: $("#cfg-po-driver").value.trim() || "Surya",
            default_vehicle: $("#cfg-po-vehicle").value.trim() || "D-8401-ED",
          } : undefined,
          settlement: $("#cfg-settlement-lead-days") ? {
            enabled: $("#cfg-settlement-enabled").checked,
            lead_days: Math.max(0, Number($("#cfg-settlement-lead-days").value || 0)),
            output_dir: $("#cfg-settlement-output-dir").value.trim() || "D:/PO/{year}/Generate Pelunasan",
            vendors: ["kertopaten"],
          } : undefined,
        }),
      });
      toast("Pengaturan disimpan ke config.toml!");
      loadSettings();
      loadAuditLogs();
      loadDashboard();
    } catch (err) { toast(err.message, true); }
  };

  // ------------------------------------------------------------------ Settlement / Pelunasan UI
  const _TERB = ["", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan", "sepuluh", "sebelas"];
  function _terbilangInt(n) {
    if (n < 0) return "minus " + _terbilangInt(-n);
    if (n < 12) return _TERB[n];
    if (n < 20) return `${_terbilangInt(n - 10)} belas`;
    if (n < 100) return `${_terbilangInt(Math.floor(n / 10))} puluh${n % 10 ? " " + _terbilangInt(n % 10) : ""}`;
    if (n < 200) return `seratus${n - 100 ? " " + _terbilangInt(n - 100) : ""}`;
    if (n < 1000) return `${_terbilangInt(Math.floor(n / 100))} ratus${n % 100 ? " " + _terbilangInt(n % 100) : ""}`;
    if (n < 2000) return `seribu${n - 1000 ? " " + _terbilangInt(n - 1000) : ""}`;
    if (n < 1e6) return `${_terbilangInt(Math.floor(n / 1e3))} ribu${n % 1e3 ? " " + _terbilangInt(n % 1e3) : ""}`;
    if (n < 1e9) return `${_terbilangInt(Math.floor(n / 1e6))} juta${n % 1e6 ? " " + _terbilangInt(n % 1e6) : ""}`;
    if (n < 1e12) return `${_terbilangInt(Math.floor(n / 1e9))} miliar${n % 1e9 ? " " + _terbilangInt(n % 1e9) : ""}`;
    return `${_terbilangInt(Math.floor(n / 1e12))} triliun${n % 1e12 ? " " + _terbilangInt(n % 1e12) : ""}`;
  }
  function terbilangIdr(n) {
    const num = Math.max(0, Math.round(Number(n) || 0));
    const w = num === 0 ? "nol" : _terbilangInt(num).replace(/\s+/g, " ").trim();
    return `${w.charAt(0).toUpperCase()}${w.slice(1)} rupiah`;
  }
  function fmtRp(n) {
    return "Rp " + Math.round(Number(n) || 0).toLocaleString("id-ID");
  }

  function settlementPill(p) {
    if ((p.vendor || "").toLowerCase() !== "kertopaten") return "";
    const st = p.settlement;
    if (!st) return "";
    const isFee = st.mode === "with_fee";
    return `<div><a class="settlement-pill ${isFee ? "st-fee" : "st-ready"}" href="/api/settlements/${st.id}/download" target="_blank" title="Unduh ${esc(st.file_name)}">📄 ${isFee ? "Pelunasan + Fee" : "Pelunasan Siap"}</a></div>`;
  }

  function renderSettlementDrawerCard(p, st) {
    if ((p.vendor || "").toLowerCase() !== "kertopaten") return "";
    if (!st) {
      return `
        <div class="settlement-card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <div>
              <strong>Surat Pelunasan Kertopaten</strong>
              <div class="muted" style="font-size:12px;">Belum dibuat (otomatis dibuat pada H-${esc(state.settings?.settlement?.lead_days ?? 3)} sebelum tanggal bayar)</div>
            </div>
            <button type="button" class="btn btn-primary btn-sm" data-open-settlement="${esc(p.po_id)}">📄 Buat Pelunasan</button>
          </div>
        </div>`;
    }
    const isFee = st.mode === "with_fee";
    return `
      <div class="settlement-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <div>
            <strong>Surat Pelunasan Kertopaten</strong>
            <span class="settlement-pill ${isFee ? "st-fee" : "st-ready"}" style="margin-left:6px;">${isFee ? "Pelunasan + Fee" : "Pelunasan Biasa"}</span>
          </div>
          <div class="btn-group">
            <a class="btn btn-primary btn-sm" href="/api/settlements/${st.id}/download" target="_blank">⬇ Unduh .docx</a>
            <button type="button" class="btn btn-secondary btn-sm" data-open-settlement="${esc(p.po_id)}">✎ Atur Fee / Revisi</button>
          </div>
        </div>
        <div class="kv-grid" style="margin-top:8px;">
          <div><div class="kv-label">No. Surat</div><div class="kv-val mono">${esc(st.settlement_no)} (sm-${String(st.seq_number).padStart(2, "0")})</div></div>
          <div><div class="kv-label">Tgl Transfer</div><div class="kv-val mono">${esc(st.settlement_date)}</div></div>
          <div><div class="kv-label">Potongan Fee</div><div class="kv-val mono">${fmtRp(st.fee_total)}</div></div>
          <div><div class="kv-label">Jumlah Ditransfer</div><div class="kv-val mono"><strong>${fmtRp(st.net_transfer)}</strong></div></div>
          <div style="grid-column:1/-1;"><div class="kv-label">File</div><div class="kv-val mono" style="font-size:12px;word-break:break-all;">${esc(st.file_path)}</div></div>
        </div>
      </div>`;
  }

  let currentStlMode = "regular";
  function setSettlementMode(mode) {
    currentStlMode = mode === "with_fee" ? "with_fee" : "regular";
    $$("#stl-mode-tabs .seg-tab").forEach((b) => b.classList.toggle("active", b.dataset.stlMode === currentStlMode));
    $("#stl-fee-section").classList.toggle("hidden", currentStlMode !== "with_fee");
    $("#stl-calc-fee-wrap").classList.toggle("hidden", currentStlMode !== "with_fee");
    if (currentStlMode === "with_fee" && !$$("#stl-fee-rows .fee-row").length) {
      appendFeeRow("", "");
    }
    recalcSettlementPreview();
  }

  function appendFeeRow(label = "", amount = "") {
    const row = document.createElement("div");
    row.className = "fee-row";
    row.innerHTML = `
      <input type="text" class="input stl-fee-label" placeholder="Bulan & Tahun, mis. September 2026" value="${esc(label)}" />
      <input type="number" min="1" step="1" class="input mono stl-fee-amt" placeholder="Nominal Rp" value="${esc(amount)}" />
      <button type="button" class="icon-btn stl-fee-del" title="Hapus baris">✕</button>
    `;
    row.querySelector(".stl-fee-del").onclick = () => { row.remove(); recalcSettlementPreview(); };
    row.querySelector(".stl-fee-amt").oninput = recalcSettlementPreview;
    $("#stl-fee-rows").appendChild(row);
  }

  function recalcSettlementPreview() {
    const poTotal = Number($("#stl-po-total").value || 0);
    let feeTotal = 0;
    if (currentStlMode === "with_fee") {
      $$("#stl-fee-rows .stl-fee-amt").forEach((inp) => { feeTotal += Math.max(0, Number(inp.value || 0)); });
    }
    const net = Math.max(0, poTotal - feeTotal);
    $("#stl-calc-po").textContent = fmtRp(poTotal);
    $("#stl-calc-fee").textContent = `- ${fmtRp(feeTotal)}`;
    $("#stl-calc-net").textContent = fmtRp(net);
    $("#stl-calc-terbilang").textContent = terbilangIdr(net);
  }

  async function openSettlementModal(poId) {
    try {
      const d = await api(`/api/payments/detail?po_id=${encodeURIComponent(poId)}`);
      const p = d.payment;
      const st = d.settlement;
      $("#stl-po-id").value = p.po_id;
      $("#stl-po-total").value = p.total;
      $("#stl-date").value = st?.settlement_date || p.pay_date;
      $("#stl-seq").value = st?.seq_number || "";
      $("#stl-summary").innerHTML = `PO <strong class="mono">${esc(p.po_id)}</strong> &bull; Total <strong class="mono">${esc(p.total_formatted)}</strong>${st ? ` &bull; Nomor aktif: <span class="mono">sm-${String(st.seq_number).padStart(2, "0")}</span>` : ""}`;
      $("#stl-fee-rows").innerHTML = "";
      if (st?.fees?.length) {
        st.fees.forEach((f) => appendFeeRow(f.label, f.amount));
      }
      setSettlementMode(st?.mode || "regular");
      $("#modal-settlement").classList.remove("hidden");
    } catch (err) { toast(err.message, true); }
  }

  $$("#stl-mode-tabs .seg-tab").forEach((btn) => {
    btn.onclick = () => setSettlementMode(btn.dataset.stlMode);
  });
  if ($("#btn-add-fee-row")) {
    $("#btn-add-fee-row").onclick = () => { appendFeeRow("", ""); recalcSettlementPreview(); };
  }
  if ($("#form-settlement")) {
    $("#form-settlement").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const po_id = $("#stl-po-id").value;
        const fees = [];
        if (currentStlMode === "with_fee") {
          $$("#stl-fee-rows .fee-row").forEach((row) => {
            const label = row.querySelector(".stl-fee-label").value.trim();
            const amount = row.querySelector(".stl-fee-amt").value.trim();
            if (label || amount) fees.push({ label, amount });
          });
        }
        const seqVal = $("#stl-seq").value.trim();
        const res = await api("/api/settlements/generate", {
          method: "POST",
          body: JSON.stringify({
            po_id,
            mode: currentStlMode,
            fees,
            settlement_date: $("#stl-date").value,
            seq_override: seqVal ? Number(seqVal) : null,
          }),
        });
        $("#modal-settlement").classList.add("hidden");
        toast(`Surat pelunasan dibuat: ${res.settlement.file_name}`);
        loadDashboard();
        loadPayments();
        openDetail(po_id);
      } catch (err) { toast(err.message, true); }
    };
  }

  function syncSettlementPresetButtons(val) {
    $$("#settlement-lead-presets .chip-btn").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.lead) === Number(val));
    });
  }
  $$("#settlement-lead-presets .chip-btn").forEach((btn) => {
    btn.onclick = () => {
      const ld = Number(btn.dataset.lead);
      $("#cfg-settlement-lead-days").value = ld;
      syncSettlementPresetButtons(ld);
    };
  });
  if ($("#cfg-settlement-lead-days")) {
    $("#cfg-settlement-lead-days").oninput = (e) => syncSettlementPresetButtons(e.target.value);
  }
  if ($("#btn-run-auto-settlements")) {
    $("#btn-run-auto-settlements").onclick = async () => {
      try {
        const res = await api("/api/settlements/run-auto", { method: "POST", body: JSON.stringify({ dry_run: false }) });
        const msg = res.count
          ? `Berhasil membuat ${res.count} surat pelunasan baru.`
          : "Tidak ada PO Kertopaten baru yang jatuh tempo dibuat pelunasannya hari ini.";
        $("#settlement-auto-feedback").textContent = msg;
        toast(msg);
        loadDashboard();
        loadPayments();
        loadAuditLogs();
      } catch (err) { toast(err.message, true); }
    };
  }

  if ($("#btn-goto-photo-po")) {
    $("#btn-goto-photo-po").onclick = () => switchView("photo-po");
  }

  window.POApp = { api, esc, toast, switchView, loadDashboard, loadPayments, getState: () => state };

  // Boot
  Promise.all([loadSettings(), loadDashboard(), loadPayments()]);
})();
