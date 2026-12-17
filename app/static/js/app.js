/**
 * Trinode-AI · Smart AT&C Loss Intelligence Platform
 * Complete Multi-Module Frontend Controller
 */

(function () {
  const state = {
    view: 'overview',
    filters: {
      feeder_months: [], feeder_circles: [], feeder_divisions: [],
      inspection_months: [], inspection_circles: [], inspection_divisions: [],
      inspection_sub_divisions: [], inspection_sections: [], irregularity_classes: ['DT', 'DAE', 'UUE', 'FSMTR', 'NOIRR'],
    },
    settings: {
      recoveryRate: Number(localStorage.getItem('trinode_recovery_rate') || 45),
      inspectionCost: Number(localStorage.getItem('trinode_insp_cost') || 2500),
      theme: localStorage.getItem('trinode_theme') || 'light',
    },
    feederQuery: { search: '', month: '', circle: '', division: '', sort_by: 'atc_loss_pct', sort_dir: 'desc', page: 1, page_size: 20 },
    inspQuery: { search: '', month: '', circle: '', division: '', section: '', irregularity: '', sort_by: 'pred_final_bill_amount_inr', sort_dir: 'desc', page: 1, page_size: 20 },
    hotspotFeederSort: 'atc_loss_pct',
    hotspotAreaLevel: 'section',
    reportState: { type: 'monthly_feeder_audit', month: '', circle: '', division: '', section: '' },
    predictorTab: 'feeder',
    lastAlerts: [],
  };

  // ------------------------------------------------------------------
  // Formatting & Helpers
  // ------------------------------------------------------------------
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmtNum = (v, d = 0) => (v === null || v === undefined || Number.isNaN(Number(v))) ? '—' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: d, minimumFractionDigits: d });
  const fmtPct = (v) => (v === null || v === undefined || Number.isNaN(Number(v))) ? '—' : `${Number(v).toFixed(1)}%`;
  const fmtINR = (v) => (v === null || v === undefined || Number.isNaN(Number(v))) ? '—' : `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
  const fmtCr = (v) => (v === null || v === undefined || Number.isNaN(Number(v))) ? '—' : `₹${Number(v).toFixed(2)} Cr`;
  const fmtLakhs = (v) => (v === null || v === undefined || Number.isNaN(Number(v))) ? '—' : `₹${Number(v).toFixed(2)} L`;

  function statusBadge(status, label) {
    const map = { critical: 'badge-critical', high: 'badge-high', elevated: 'badge-elevated', normal: 'badge-normal' };
    return `<span class="badge ${map[status] || 'badge-neutral'}">${esc(label || status)}</span>`;
  }

  function irrBadge(cls) {
    const map = { DT: 'badge-critical', DAE: 'badge-high', UUE: 'badge-elevated', FSMTR: 'badge-neutral', NOIRR: 'badge-normal' };
    return `<span class="badge ${map[cls] || 'badge-neutral'} mono">${esc(cls)}</span>`;
  }

  function animateCounter(el, target, formatter) {
    if (!el || target === null || target === undefined || Number.isNaN(Number(target))) return;
    const end = Number(target);
    const start = 0;
    const duration = 520;
    const t0 = performance.now();
    function step(now) {
      const progress = Math.min((now - t0) / duration, 1);
      const eased = 1 - Math.pow(1 - progress, 3);
      el.textContent = formatter(start + (end - start) * eased);
      if (progress < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  async function apiGet(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async function apiPost(url, body = {}) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  function renderIcons() {
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons();
    }
  }

  function showSkeleton() {
    document.getElementById('workspace').innerHTML = `
      <div class="kpi-grid">
        ${Array(4).fill('<div class="card"><div class="skeleton" style="height:14px;width:55%;margin-bottom:10px;"></div><div class="skeleton" style="height:30px;width:70%;"></div></div>').join('')}
      </div>
      <div class="grid-2">
        <div class="card"><div class="skeleton" style="height:260px;"></div></div>
        <div class="card"><div class="skeleton" style="height:260px;"></div></div>
      </div>`;
  }

  function unavailableBanner(title, detail) {
    return `
      <div class="empty-state">
        <h3>${esc(title)}</h3>
        <p style="max-width:600px;margin:8px auto 16px;">${esc(detail)}</p>
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
          <button class="btn btn-primary" onclick="window.TrinodeApp.refreshData()">Reload Prediction Artifacts</button>
          <button class="btn" onclick="window.TrinodeApp.navigate('data-overview')">Check Data Management</button>
        </div>
      </div>`;
  }

  function pageHeader(title, subtitle, rightHtml = '') {
    return `
      <div class="page-header">
        <div>
          <h1 class="page-title">${esc(title)}</h1>
          <p class="page-subtitle">${esc(subtitle)}</p>
        </div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          ${rightHtml}
          <span class="governance-pill">
            <i data-lucide="shield-check" style="width:14px;height:14px;"></i>
            Human Verification Required · Zero Auto-Penalties
          </span>
        </div>
      </div>`;
  }

  function optionsHtml(items, selected, placeholder) {
    return `<option value="">${esc(placeholder)}</option>` +
      items.map((v) => `<option value="${esc(v)}" ${v === selected ? 'selected' : ''}>${esc(v)}</option>`).join('');
  }

  // ------------------------------------------------------------------
  // 1. OVERVIEW (Focused Executive Homepage)
  // ------------------------------------------------------------------
  async function renderOverview() {
    const recRate = state.settings.recoveryRate / 100;
    const data = await apiGet(`/api/overview?recovery_rate=${recRate}`);
    const k = data.kpis;
    state.lastAlerts = data.alerts || [];
    updateNotifPopover();

    const ws = document.getElementById('workspace');
    ws.innerHTML = `<div class="view-fade">
      ${pageHeader(
        'Electricity Distribution Intelligence',
        'AI-powered AT&C loss decomposition, feeder energy auditing, and evidence-backed vigilance prioritization for electricity distribution utilities.'
      )}

      <div class="kpi-grid">
        <div class="card card-hover kpi-card">
          <div class="kpi-label">Total Feeders Analysed</div>
          <div class="kpi-value" id="kpiFeeders">${k.total_feeders_analysed !== null ? fmtNum(k.total_feeders_analysed) : 'Unavailable'}</div>
          <div class="kpi-sub">${k.total_feeder_months ? `${fmtNum(k.total_feeder_months)} feeder-month records` : 'Awaiting feeder parquet'}</div>
        </div>
        <div class="card card-hover kpi-card accent-burgundy">
          <div class="kpi-label">Average AT&amp;C Loss</div>
          <div class="kpi-value" id="kpiAtc">${k.avg_atc_loss_pct !== null ? fmtPct(k.avg_atc_loss_pct) : 'Unavailable'}</div>
          <div class="kpi-sub">OERC state benchmark: 14.6%</div>
        </div>
        <div class="card card-hover kpi-card accent-orange">
          <div class="kpi-label">Feeders Requiring Attention</div>
          <div class="kpi-value" id="kpiAttn">${k.feeders_requiring_attention !== null ? fmtNum(k.feeders_requiring_attention) : 'Unavailable'}</div>
          <div class="kpi-sub">${k.critical_feeders_count !== null ? `${fmtNum(k.critical_feeders_count)} critical (≥35% loss)` : 'Threshold: ≥25% AT&C loss'}</div>
        </div>
        <div class="card card-hover kpi-card accent-amber">
          <div class="kpi-label">Total Predicted Assessment</div>
          <div class="kpi-value" id="kpiAssess">${k.total_predicted_assessment_cr !== null ? fmtCr(k.total_predicted_assessment_cr) : 'Unavailable'}</div>
          <div class="kpi-sub">${k.total_inspections ? `Across ${fmtNum(k.total_inspections)} predicted inspections` : 'Awaiting inspection parquet'}</div>
        </div>
        <div class="card card-hover kpi-card accent-emerald">
          <div class="kpi-label">Potential Recoverable Revenue</div>
          <div class="kpi-value" id="kpiRec">${k.potential_recoverable_cr !== null ? fmtCr(k.potential_recoverable_cr) : 'Unavailable'}</div>
          <div class="kpi-sub">At ${k.recovery_rate_assumption_pct}% realization assumption</div>
        </div>
        <div class="card card-hover kpi-card accent-orange">
          <div class="kpi-label">High-Priority Inspection Areas</div>
          <div class="kpi-value" id="kpiAreas">${k.high_priority_sections !== null ? fmtNum(k.high_priority_sections) : 'Unavailable'}</div>
          <div class="kpi-sub">Sections ≥ ₹5L predicted assessment</div>
        </div>
      </div>

      ${!k.data_available ? unavailableBanner(
        'Real Prediction Artifacts Not Loaded',
        `Expected parquet files were not found in ${data.out_dir}. Run ml/03_train_v2.py and ml/04_train_v3.py or configure S3_OUT_DIR. This platform never fabricates synthetic data.`
      ) : `
        <div class="grid-2">
          <div class="card">
            <div class="card-header">
              <div>
                <h3 class="card-title">Monthly AT&amp;C Loss Trend</h3>
                <div class="card-caption">Predicted average AT&amp;C loss (%) across audited feeders</div>
              </div>
              <button class="btn btn-sm" onclick="window.TrinodeApp.navigate('feeder-atc')">View Analysis</button>
            </div>
            <div class="chart-box"><canvas id="chartOverviewAtc"></canvas></div>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h3 class="card-title">Billing vs Collection Efficiency</h3>
                <div class="card-caption">Separating metering/billing gaps from revenue collection shortfalls</div>
              </div>
              <button class="btn btn-sm" onclick="window.TrinodeApp.navigate('feeder-billing')">Decompose</button>
            </div>
            <div class="chart-box"><canvas id="chartOverviewEff"></canvas></div>
          </div>
        </div>

        <div class="grid-2">
          <div class="card">
            <div class="card-header">
              <div>
                <h3 class="card-title">Top 5 High-Loss Feeders</h3>
                <div class="card-caption">Click any feeder to inspect full energy balance &amp; SHAP reasons</div>
              </div>
              <button class="btn btn-sm" onclick="window.TrinodeApp.navigate('hotspot-feeders')">View All</button>
            </div>
            <div class="chart-box-sm"><canvas id="chartTop5Feeders"></canvas></div>
            <div class="table-wrap" style="margin-top:12px;">
              <table class="data-table">
                <thead><tr><th>Feeder</th><th>Month</th><th class="num">Billing %</th><th class="num">Coll %</th><th class="num">AT&amp;C Loss</th></tr></thead>
                <tbody>
                  ${data.top5_feeders.map((r) => `
                    <tr class="clickable" onclick="window.TrinodeApp.openFeederModal('${esc(r.feeder_mask_id)}')">
                      <td><strong>${esc(r.feeder_name)}</strong><div class="mono" style="font-size:11px;color:var(--text-muted);">${esc(r.feeder_mask_id)}</div></td>
                      <td class="mono">${esc(r.month)}</td>
                      <td class="num">${fmtPct(r.billing_eff_pct)}</td>
                      <td class="num">${fmtPct(r.collection_eff_pct)}</td>
                      <td class="num">${statusBadge('critical', fmtPct(r.atc_loss_pct))}</td>
                    </tr>`).join('')}
                </tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h3 class="card-title">Top 5 Inspection Hotspots</h3>
                <div class="card-caption">Ranked by predicted assessment (subject to human field verification)</div>
              </div>
              <button class="btn btn-sm" onclick="window.TrinodeApp.navigate('hotspot-areas')">View All</button>
            </div>
            <div class="chart-box-sm"><canvas id="chartTop5Sections"></canvas></div>
            <div class="table-wrap" style="margin-top:12px;">
              <table class="data-table">
                <thead><tr><th>Section</th><th>Division</th><th class="num">Targets</th><th>Top Class</th><th class="num">Est. Assessment</th></tr></thead>
                <tbody>
                  ${data.top5_sections.map((r) => `
                    <tr class="clickable" onclick="window.TrinodeApp.navigate('hotspot-areas')">
                      <td><strong>${esc(r.section)}</strong></td>
                      <td>${esc(r.division)}</td>
                      <td class="num mono">${fmtNum(r.n_targets)}</td>
                      <td>${irrBadge(r.top_irregularity)}</td>
                      <td class="num mono">${fmtLakhs(r.est_assessment_lakhs)}</td>
                    </tr>`).join('')}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      `}

      <div class="card" style="margin-top:18px;">
        <div class="card-header">
          <div>
            <h3 class="card-title">Priority Alerts &amp; Data Notices</h3>
            <div class="card-caption">Actionable governance, loss, and data quality alerts</div>
          </div>
        </div>
        <div class="alert-list">
          ${data.alerts.length ? data.alerts.map((a) => `
            <div class="alert-item ${esc(a.severity)}">
              <div>
                <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.05em;color:var(--text-muted);">${esc(a.category)}</div>
                <div style="font-weight:600;margin:2px 0;">${esc(a.title)}</div>
                <div style="font-size:12.5px;color:var(--text-secondary);">${esc(a.detail)}</div>
              </div>
              <button class="btn btn-sm" onclick="window.TrinodeApp.navigate('${esc(a.target_view)}')">View All</button>
            </div>`).join('') : '<div style="color:var(--text-muted);">No active alerts.</div>'}
        </div>
      </div>
    </div>`;

    if (k.data_available) {
      animateCounter(document.getElementById('kpiFeeders'), k.total_feeders_analysed, (v) => fmtNum(v, 0));
      animateCounter(document.getElementById('kpiAtc'), k.avg_atc_loss_pct, (v) => `${v.toFixed(1)}%`);
      animateCounter(document.getElementById('kpiAttn'), k.feeders_requiring_attention, (v) => fmtNum(v, 0));
      animateCounter(document.getElementById('kpiAssess'), k.total_predicted_assessment_cr, (v) => `₹${v.toFixed(2)} Cr`);
      animateCounter(document.getElementById('kpiRec'), k.potential_recoverable_cr, (v) => `₹${v.toFixed(2)} Cr`);
      animateCounter(document.getElementById('kpiAreas'), k.high_priority_sections, (v) => fmtNum(v, 0));

      const p = window.TrinodeCharts.palette();
      const months = data.monthly_trend.map((m) => m.month);
      window.TrinodeCharts.create('chartOverviewAtc', {
        type: 'line',
        data: {
          labels: months,
          datasets: [{
            label: 'Predicted AT&C Loss (%)',
            data: data.monthly_trend.map((m) => m.avg_atc_loss_pct),
            borderColor: p.burgundy,
            backgroundColor: 'rgba(127, 29, 29, 0.12)',
            fill: true,
            tension: 0.32,
            pointRadius: 4,
          }],
        },
        options: { scales: { y: { title: { display: true, text: 'AT&C Loss (%)', color: p.text } } } },
      });

      window.TrinodeCharts.create('chartOverviewEff', {
        type: 'bar',
        data: {
          labels: months,
          datasets: [
            { label: 'Billing Efficiency (%)', data: data.monthly_trend.map((m) => m.avg_billing_eff_pct), backgroundColor: p.forest, borderRadius: 4 },
            { label: 'Collection Efficiency (%)', data: data.monthly_trend.map((m) => m.avg_collection_eff_pct), backgroundColor: p.amber, borderRadius: 4 },
          ],
        },
        options: { scales: { y: { max: 110, title: { display: true, text: 'Efficiency (%)', color: p.text } } } },
      });

      window.TrinodeCharts.create('chartTop5Feeders', {
        type: 'bar',
        data: {
          labels: data.top5_feeders.map((f) => f.feeder_name.slice(0, 18)),
          datasets: [{ label: 'Predicted AT&C Loss (%)', data: data.top5_feeders.map((f) => f.atc_loss_pct), backgroundColor: p.orange, borderRadius: 5 }],
        },
        options: { indexAxis: 'y', plugins: { legend: { display: false } }, scales: { x: { title: { display: true, text: 'AT&C Loss (%)', color: p.text } } } },
      });

      window.TrinodeCharts.create('chartTop5Sections', {
        type: 'bar',
        data: {
          labels: data.top5_sections.map((s) => s.section.slice(0, 18)),
          datasets: [{ label: 'Predicted Assessment (₹ Lakhs)', data: data.top5_sections.map((s) => s.est_assessment_lakhs), backgroundColor: p.emerald, borderRadius: 5 }],
        },
        options: { indexAxis: 'y', plugins: { legend: { display: false } }, scales: { x: { title: { display: true, text: '₹ Lakhs', color: p.text } } } },
      });
    }
    renderIcons();
  }

  // ------------------------------------------------------------------
  // 2. FEEDER INTELLIGENCE (Audit, AT&C, Billing Eff, Collection Eff)
  // ------------------------------------------------------------------
  async function renderFeederModule(submode) {
    const modeConfig = {
      'feeder-audit': { title: 'Feeder Energy & Revenue Audit', sub: 'Monthly feeder-level energy balance, predicted billed & collected revenue, and AT&C loss decomposition.', defaultSort: 'atc_loss_pct', defaultDir: 'desc' },
      'feeder-atc': { title: 'AT&C Loss Analysis', sub: 'AT&C Loss = [1 − (Billing Efficiency × Collection Efficiency)] × 100 across audited feeders and months.', defaultSort: 'atc_loss_pct', defaultDir: 'desc' },
      'feeder-billing': { title: 'Billing Efficiency Audit', sub: 'Identifying feeders with abnormal energy gaps between input kWh and predicted billed kWh.', defaultSort: 'billing_eff_pct', defaultDir: 'asc' },
      'feeder-collection': { title: 'Collection Efficiency & Revenue Gap', sub: 'Isolating commercial collection shortfalls from technical/billing energy losses.', defaultSort: 'collection_eff_pct', defaultDir: 'asc' },
    }[submode];

    if (state._lastFeederSubmode !== submode) {
      state.feederQuery.sort_by = modeConfig.defaultSort;
      state.feederQuery.sort_dir = modeConfig.defaultDir;
      state.feederQuery.page = 1;
      state._lastFeederSubmode = submode;
    }

    const q = state.feederQuery;
    const params = new URLSearchParams({
      search: q.search, month: q.month, circle: q.circle, division: q.division,
      sort_by: q.sort_by, sort_dir: q.sort_dir, page: q.page, page_size: q.page_size,
    });
    const data = await apiGet(`/api/feeders?${params.toString()}`);

    const ws = document.getElementById('workspace');
    if (!data.data_available) {
      ws.innerHTML = `<div class="view-fade">${pageHeader(modeConfig.title, modeConfig.sub)}${unavailableBanner('Feeder Predictions Unavailable', 'dashboard_p3_feeders.parquet was not found in S3_OUT_DIR. Run ml/04_train_v3.py to generate feeder predictions.')}</div>`;
      renderIcons();
      return;
    }

    const s = data.summary;
    const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));

    ws.innerHTML = `<div class="view-fade">
      ${pageHeader(modeConfig.title, modeConfig.sub)}

      <div class="kpi-grid">
        <div class="card kpi-card"><div class="kpi-label">Total Input Energy</div><div class="kpi-value">${fmtNum(s.total_input_mwh, 1)} <span style="font-size:15px;">MWh</span></div><div class="kpi-sub">${fmtNum(s.unique_feeders)} unique feeders</div></div>
        <div class="card kpi-card accent-emerald"><div class="kpi-label">Predicted Billed Energy</div><div class="kpi-value">${fmtNum(s.total_billed_mwh, 1)} <span style="font-size:15px;">MWh</span></div><div class="kpi-sub">Avg Billing Eff: ${fmtPct(s.avg_billing_eff_pct)}</div></div>
        <div class="card kpi-card accent-amber"><div class="kpi-label">Avg Collection Efficiency</div><div class="kpi-value">${fmtPct(s.avg_collection_eff_pct)}</div><div class="kpi-sub">${s.total_revenue_gap_inr !== null ? `Rev Gap: ${fmtCr(s.total_revenue_gap_inr / 1e7)}` : 'Re-run v3 for ₹ revenue cols'}</div></div>
        <div class="card kpi-card accent-burgundy"><div class="kpi-label">Avg Predicted AT&amp;C Loss</div><div class="kpi-value">${fmtPct(s.avg_atc_loss_pct)}</div><div class="kpi-sub">${fmtNum(s.abnormal_energy_gap_count)} abnormal energy gaps (&lt;65% BE)</div></div>
      </div>

      ${data.historical_monthly && data.historical_monthly.length ? `
        <div class="card" style="margin-bottom:18px;">
          <div class="card-header">
            <div>
              <h3 class="card-title">Historical Actual Monthly AT&amp;C &amp; Efficiency Baseline</h3>
              <div class="card-caption">Actual historical averages from training &amp; validation splits (explicitly separated from test predictions)</div>
            </div>
          </div>
          <div class="chart-box-sm"><canvas id="chartFeederHistorical"></canvas></div>
        </div>` : ''}

      <div class="filter-bar">
        <input class="input" id="fSearch" placeholder="Search feeder ID / name…" value="${esc(q.search)}" style="min-width:210px;" />
        <select class="select" id="fMonth">${optionsHtml(state.filters.feeder_months, q.month, 'All Months')}</select>
        <select class="select" id="fCircle">${optionsHtml(state.filters.feeder_circles, q.circle, 'All Circles')}</select>
        <select class="select" id="fDiv">${optionsHtml(state.filters.feeder_divisions, q.division, 'All Divisions')}</select>
        <button class="btn btn-primary btn-sm" id="fApplyBtn">Apply Filters</button>
        <button class="btn btn-sm" id="fResetBtn">Reset</button>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Feeder-Level Audit Ledger (Predicted)</h3>
            <div class="card-caption">Click any row to open the detailed feeder profile, trends, and TreeSHAP explanation</div>
          </div>
          <span class="badge badge-neutral mono">${fmtNum(data.total)} records</span>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th class="sortable" data-sort="feeder_mask_id">Feeder Code</th>
                <th class="sortable" data-sort="month">Month</th>
                <th>Division</th>
                <th class="num sortable" data-sort="input_energy_kwh">Input kWh</th>
                <th class="num sortable" data-sort="pred_billed_energy_kwh">Pred Billed kWh</th>
                <th class="num sortable" data-sort="pred_amount_billed_inr">Pred Billed ₹</th>
                <th class="num sortable" data-sort="pred_amount_collected_inr">Pred Collected ₹</th>
                <th class="num sortable" data-sort="billing_eff_pct">Billing %</th>
                <th class="num sortable" data-sort="collection_eff_pct">Coll %</th>
                <th class="num sortable" data-sort="atc_loss_pct">AT&amp;C Loss %</th>
              </tr>
            </thead>
            <tbody>
              ${data.rows.map((r) => `
                <tr class="clickable" onclick="window.TrinodeApp.openFeederModal('${esc(r.feeder_mask_id)}')">
                  <td><strong>${esc(r.feeder_name)}</strong><div class="mono" style="font-size:11px;color:var(--text-muted);">${esc(r.feeder_mask_id)}</div></td>
                  <td class="mono">${esc(r.month)}</td>
                  <td>${esc(r.division)}</td>
                  <td class="num mono">${fmtNum(r.input_energy_kwh, 0)}</td>
                  <td class="num mono">${fmtNum(r.pred_billed_energy_kwh, 0)}</td>
                  <td class="num mono">${fmtINR(r.pred_amount_billed_inr)}</td>
                  <td class="num mono">${fmtINR(r.pred_amount_collected_inr)}</td>
                  <td class="num">${fmtPct(r.billing_eff_pct)}</td>
                  <td class="num">${fmtPct(r.collection_eff_pct)}</td>
                  <td class="num">${statusBadge(r.status, fmtPct(r.atc_loss_pct))}</td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>
        <div class="pagination">
          <span>Page ${data.page} of ${totalPages} (${fmtNum(data.total)} rows)</span>
          <div style="display:flex;gap:8px;">
            <button class="btn btn-sm" ${data.page <= 1 ? 'disabled' : ''} id="fPrevPage">Previous</button>
            <button class="btn btn-sm" ${data.page >= totalPages ? 'disabled' : ''} id="fNextPage">Next</button>
          </div>
        </div>
      </div>
    </div>`;

    if (data.historical_monthly && data.historical_monthly.length) {
      const p = window.TrinodeCharts.palette();
      window.TrinodeCharts.create('chartFeederHistorical', {
        type: 'line',
        data: {
          labels: data.historical_monthly.map((m) => m.month_str),
          datasets: [
            { label: 'Historical Actual AT&C Loss (%)', data: data.historical_monthly.map((m) => m.avg_atc_loss_pct), borderColor: p.burgundy, tension: 0.3 },
            { label: 'Historical Billing Eff (%)', data: data.historical_monthly.map((m) => m.avg_billing_eff_pct), borderColor: p.forest, tension: 0.3 },
            { label: 'Historical Collection Eff (%)', data: data.historical_monthly.map((m) => m.avg_collection_eff_pct), borderColor: p.amber, tension: 0.3 },
          ],
        },
      });
    }

    document.getElementById('fApplyBtn')?.addEventListener('click', () => {
      state.feederQuery.search = document.getElementById('fSearch').value.trim();
      state.feederQuery.month = document.getElementById('fMonth').value;
      state.feederQuery.circle = document.getElementById('fCircle').value;
      state.feederQuery.division = document.getElementById('fDiv').value;
      state.feederQuery.page = 1;
      renderFeederModule(submode);
    });
    document.getElementById('fResetBtn')?.addEventListener('click', () => {
      state.feederQuery = { search: '', month: '', circle: '', division: '', sort_by: modeConfig.defaultSort, sort_dir: modeConfig.defaultDir, page: 1, page_size: 20 };
      renderFeederModule(submode);
    });
    document.getElementById('fPrevPage')?.addEventListener('click', () => { state.feederQuery.page--; renderFeederModule(submode); });
    document.getElementById('fNextPage')?.addEventListener('click', () => { state.feederQuery.page++; renderFeederModule(submode); });
    ws.querySelectorAll('th.sortable').forEach((th) => {
      th.addEventListener('click', () => {
        const col = th.dataset.sort;
        if (state.feederQuery.sort_by === col) {
          state.feederQuery.sort_dir = state.feederQuery.sort_dir === 'desc' ? 'asc' : 'desc';
        } else {
          state.feederQuery.sort_by = col;
          state.feederQuery.sort_dir = 'desc';
        }
        state.feederQuery.page = 1;
        renderFeederModule(submode);
      });
    });
    renderIcons();
  }

  // Feeder Detail Modal
  async function openFeederModal(feederId) {
    const modal = document.getElementById('detailModal');
    const titleEl = document.getElementById('modalTitle');
    const subEl = document.getElementById('modalSubtitle');
    const bodyEl = document.getElementById('modalBody');
    titleEl.textContent = `Feeder ${feederId}`;
    subEl.textContent = 'Loading feeder energy audit & TreeSHAP explanation…';
    bodyEl.innerHTML = '<div class="skeleton" style="height:240px;"></div>';
    modal.classList.add('open');

    const d = await apiGet(`/api/feeders/${encodeURIComponent(feederId)}`);
    if (!d.found) {
      bodyEl.innerHTML = unavailableBanner('Feeder Not Found', 'No records matched this feeder ID.');
      return;
    }
    const s = d.summary;
    const exp = d.explainability;
    titleEl.textContent = d.feeder_name;
    subEl.innerHTML = `<span class="mono">${esc(d.feeder_mask_id)}</span> · Circle: ${esc(d.circle)} · Division: ${esc(d.division)} · Substation: ${esc(d.substation)} · Rank #${d.rank} of ${d.total_feeders}`;

    const maxShap = exp.shap_contributions.length ? Math.max(...exp.shap_contributions.map((x) => Math.abs(x.shap)), 1e-6) : 1;

    bodyEl.innerHTML = `
      <div class="kpi-grid" style="margin-bottom:16px;">
        <div class="card kpi-card accent-burgundy"><div class="kpi-label">Avg AT&amp;C Loss</div><div class="kpi-value">${fmtPct(s.avg_atc_loss_pct)}</div><div class="kpi-sub">Peak: ${fmtPct(s.max_atc_loss_pct)}</div></div>
        <div class="card kpi-card accent-emerald"><div class="kpi-label">Billing Efficiency</div><div class="kpi-value">${fmtPct(s.avg_billing_eff_pct)}</div><div class="kpi-sub">${fmtNum(s.total_billed_kwh)} / ${fmtNum(s.total_input_kwh)} kWh</div></div>
        <div class="card kpi-card accent-amber"><div class="kpi-label">Collection Efficiency</div><div class="kpi-value">${fmtPct(s.avg_collection_eff_pct)}</div><div class="kpi-sub">Rev Gap: ${fmtINR(s.total_revenue_gap_inr)}</div></div>
      </div>

      <div class="grid-2">
        <div class="card"><h4 style="margin:0 0 8px;">Input vs Predicted Billed Energy (kWh)</h4><div class="chart-box-sm"><canvas id="modalFeederEnergyChart"></canvas></div></div>
        <div class="card"><h4 style="margin:0 0 8px;">AT&amp;C Loss &amp; Efficiency Trend (%)</h4><div class="chart-box-sm"><canvas id="modalFeederTrendChart"></canvas></div></div>
      </div>

      <div class="explain-box">
        <h4>Why This Feeder Is Flagged · Primary Driver: ${esc(exp.primary_driver)}</h4>
        <ul>${exp.reasons.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
        <h4 style="margin-top:12px;">Suggested Corrective Actions</h4>
        <ul>${exp.corrective_actions.map((a) => `<li>${esc(a)}</li>`).join('')}</ul>
      </div>

      <div class="card" style="margin-top:14px;">
        <h4 style="margin:0 0 10px;">Model Feature Attribution (Native LightGBM TreeSHAP)</h4>
        ${exp.shap_available ? exp.shap_contributions.map((sh) => `
          <div class="shap-bar-row">
            <span>${esc(sh.label)}</span>
            <div class="shap-track"><div class="shap-fill ${sh.shap < 0 ? 'neg' : ''}" style="width:${Math.min(100, (Math.abs(sh.shap) / maxShap) * 100).toFixed(1)}%;"></div></div>
            <span class="mono num">${sh.shap >= 0 ? '+' : ''}${sh.shap.toFixed(4)}</span>
          </div>`).join('') : '<div style="font-size:12.5px;color:var(--text-muted);">TreeSHAP values not yet persisted in this parquet. Re-run <code>ml/04_train_v3.py</code> to compute exact native TreeSHAP attributions (never fabricated).</div>'}
      </div>`;

    const p = window.TrinodeCharts.palette();
    const labels = d.monthly.map((m) => m.month);
    window.TrinodeCharts.create('modalFeederEnergyChart', {
      type: 'bar',
      data: {
        labels,
        datasets: [
          { label: 'Input Energy (kWh)', data: d.monthly.map((m) => m.input_energy_kwh), backgroundColor: p.sand },
          { label: 'Pred Billed Energy (kWh)', data: d.monthly.map((m) => m.pred_billed_energy_kwh), backgroundColor: p.forest },
        ],
      },
    });
    window.TrinodeCharts.create('modalFeederTrendChart', {
      type: 'line',
      data: {
        labels,
        datasets: [
          { label: 'AT&C Loss (%)', data: d.monthly.map((m) => m.atc_loss_pct), borderColor: p.burgundy, tension: 0.3 },
          { label: 'Billing Eff (%)', data: d.monthly.map((m) => m.billing_eff_pct), borderColor: p.emerald, tension: 0.3 },
          { label: 'Collection Eff (%)', data: d.monthly.map((m) => m.collection_eff_pct), borderColor: p.amber, tension: 0.3 },
        ],
      },
    });
    renderIcons();
  }

  // ------------------------------------------------------------------
  // 3. INSPECTION INTELLIGENCE (Predictions, Irregularity, Assessment)
  // ------------------------------------------------------------------
  async function renderInspectionModule(submode) {
    const titles = {
      'insp-predictions': ['Inspection Predictions Ledger', 'Predicted irregularity classes (DT, DAE, UUE, FSMTR, NOIRR) and assessment amounts with masked consumer IDs and model confidence.'],
      'insp-irregularity': ['Irregularity Class Distribution & Rare-Class Transparency', 'Comparing predicted inspection outcomes against historical enforcement records across all five irregularity classes.'],
      'insp-assessment': ['Assessment Estimation & Monthly Trends', 'Expected assessment totals, assessment per 100 inspections, and historical vs predicted comparison.'],
    };
    const [title, sub] = titles[submode];
    const q = state.inspQuery;
    const [analytics, listData] = await Promise.all([
      apiGet(`/api/inspections/analytics?circle=${encodeURIComponent(q.circle)}&division=${encodeURIComponent(q.division)}&section=${encodeURIComponent(q.section)}&month=${encodeURIComponent(q.month)}`),
      apiGet(`/api/inspections/list?${new URLSearchParams(q).toString()}`),
    ]);

    const ws = document.getElementById('workspace');
    if (!analytics.data_available) {
      ws.innerHTML = `<div class="view-fade">${pageHeader(title, sub)}${unavailableBanner('Inspection Predictions Unavailable', 'dashboard_p3_inspections.parquet was not found in S3_OUT_DIR. Run ml/03_train_v2.py to generate predictions.')}</div>`;
      renderIcons();
      return;
    }

    const totalPages = Math.max(1, Math.ceil(listData.total / listData.page_size));
    ws.innerHTML = `<div class="view-fade">
      ${pageHeader(title, sub)}

      <div class="explain-box" style="margin-top:0;margin-bottom:18px;border-left-color:var(--amber);">
        <h4 style="color:var(--amber);">Selection Bias &amp; Verification Notice</h4>
        <div style="font-size:12.5px;color:var(--text-secondary);">${esc(analytics.bias_disclaimer)}</div>
      </div>

      <div class="kpi-grid">
        <div class="card kpi-card"><div class="kpi-label">Predicted Inspections</div><div class="kpi-value">${fmtNum(analytics.total_inspections)}</div><div class="kpi-sub">All records labeled Unverified</div></div>
        <div class="card kpi-card accent-amber"><div class="kpi-label">Total Predicted Assessment</div><div class="kpi-value">${fmtCr(analytics.total_predicted_assessment_inr / 1e7)}</div><div class="kpi-sub">Avg: ${fmtINR(analytics.avg_predicted_assessment_inr)} / case</div></div>
        <div class="card kpi-card accent-orange"><div class="kpi-label">Expected / 100 Inspections</div><div class="kpi-value">${fmtLakhs(analytics.expected_per_100_inspections_inr / 1e5)}</div><div class="kpi-sub">Assessment (≠ realized revenue)</div></div>
        <div class="card kpi-card accent-emerald"><div class="kpi-label">Mean Model Confidence</div><div class="kpi-value">${analytics.avg_confidence !== null ? fmtPct(analytics.avg_confidence * 100) : 'Not Stored'}</div><div class="kpi-sub">Max class probability average</div></div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><div><h3 class="card-title">Irregularity Distribution (All 5 Classes)</h3><div class="card-caption">Predicted vs Historical shares (DT, DAE, UUE, FSMTR, NOIRR)</div></div></div>
          <div class="chart-box"><canvas id="chartIrrDist"></canvas></div>
        </div>
        <div class="card">
          <div class="card-header"><div><h3 class="card-title">Monthly Inspection &amp; Assessment Trend</h3><div class="card-caption">Predicted monthly assessment (₹ Lakhs) and inspection volume</div></div></div>
          <div class="chart-box"><canvas id="chartInspMonthly"></canvas></div>
        </div>
      </div>

      <div class="card" style="margin-bottom:18px;">
        <div class="card-header"><div><h3 class="card-title">Five-Class Irregularity Breakdown</h3><div class="card-caption">Transparent rare-class counts and historical vs predicted comparison</div></div></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Class</th><th>Description</th><th class="num">Predicted Cases</th><th class="num">Pred Share %</th><th class="num">Historical Share %</th><th class="num">Avg Pred Assessment</th></tr></thead>
            <tbody>
              ${analytics.class_distribution.map((c) => `
                <tr>
                  <td>${irrBadge(c.class)}</td>
                  <td>${esc(c.description)}</td>
                  <td class="num mono">${fmtNum(c.predicted_count)}</td>
                  <td class="num">${fmtPct(c.predicted_pct)}</td>
                  <td class="num">${c.historical_pct !== null ? fmtPct(c.historical_pct) : '—'}</td>
                  <td class="num mono">${fmtINR(c.predicted_avg_assessment_inr)}</td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>
      </div>

      <div class="filter-bar">
        <input class="input" id="iSearch" placeholder="Search section, division, masked ID…" value="${esc(q.search)}" style="min-width:200px;" />
        <select class="select" id="iDiv">${optionsHtml(state.filters.inspection_divisions, q.division, 'All Divisions')}</select>
        <select class="select" id="iSec">${optionsHtml(state.filters.inspection_sections, q.section, 'All Sections')}</select>
        <select class="select" id="iIrr">${optionsHtml(state.filters.irregularity_classes, q.irregularity, 'All 5 Classes')}</select>
        <select class="select" id="iMonth">${optionsHtml(state.filters.inspection_months, q.month, 'All Months')}</select>
        <button class="btn btn-primary btn-sm" id="iApplyBtn">Filter</button>
        <button class="btn btn-sm" id="iResetBtn">Reset</button>
      </div>

      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Individual Inspection Predictions (Masked Consumer IDs)</h3><div class="card-caption">Click any row to view class probabilities &amp; TreeSHAP assessment drivers</div></div>
          <span class="badge badge-neutral mono">${fmtNum(listData.total)} records</span>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Masked ID</th><th>Date</th><th>Circle</th><th>Division</th><th>Section</th><th>Pred Class</th><th class="num">Confidence</th><th class="num">Pred Assessment</th></tr></thead>
            <tbody>
              ${listData.rows.map((r, idx) => `
                <tr class="clickable" data-insp-idx="${idx}">
                  <td class="mono">${esc(r.consumer_id_masked)}</td>
                  <td class="mono">${esc(r.inspection_date)}</td>
                  <td>${esc(r.circle_name)}</td>
                  <td>${esc(r.division)}</td>
                  <td>${esc(r.section)}</td>
                  <td>${irrBadge(r.pred_irregularity)}</td>
                  <td class="num mono">${r.pred_confidence !== null ? fmtPct(r.pred_confidence * 100) : '—'}</td>
                  <td class="num mono">${fmtINR(r.pred_final_bill_amount_inr)}</td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>
        <div class="pagination">
          <span>Page ${listData.page} of ${totalPages}</span>
          <div style="display:flex;gap:8px;">
            <button class="btn btn-sm" ${listData.page <= 1 ? 'disabled' : ''} id="iPrevPage">Previous</button>
            <button class="btn btn-sm" ${listData.page >= totalPages ? 'disabled' : ''} id="iNextPage">Next</button>
          </div>
        </div>
      </div>
    </div>`;

    const p = window.TrinodeCharts.palette();
    window.TrinodeCharts.create('chartIrrDist', {
      type: 'bar',
      data: {
        labels: analytics.class_distribution.map((c) => c.class),
        datasets: [
          { label: 'Predicted Share (%)', data: analytics.class_distribution.map((c) => c.predicted_pct), backgroundColor: p.forest, borderRadius: 4 },
          { label: 'Historical Share (%)', data: analytics.class_distribution.map((c) => c.historical_pct ?? 0), backgroundColor: p.amber, borderRadius: 4 },
        ],
      },
    });
    window.TrinodeCharts.create('chartInspMonthly', {
      type: 'line',
      data: {
        labels: analytics.monthly_trends.map((m) => m.month_ym),
        datasets: [
          { label: 'Predicted Assessment (₹ Lakhs)', data: analytics.monthly_trends.map((m) => +(m.total_assessment_inr / 1e5).toFixed(2)), borderColor: p.orange, backgroundColor: 'rgba(200, 90, 50, 0.14)', fill: true, tension: 0.3 },
        ],
      },
    });

    ws.querySelectorAll('tr[data-insp-idx]').forEach((tr) => {
      tr.addEventListener('click', () => openInspectionModal(listData.rows[Number(tr.dataset.inspIdx)]));
    });
    document.getElementById('iApplyBtn')?.addEventListener('click', () => {
      state.inspQuery.search = document.getElementById('iSearch').value.trim();
      state.inspQuery.division = document.getElementById('iDiv').value;
      state.inspQuery.section = document.getElementById('iSec').value;
      state.inspQuery.irregularity = document.getElementById('iIrr').value;
      state.inspQuery.month = document.getElementById('iMonth').value;
      state.inspQuery.page = 1;
      renderInspectionModule(submode);
    });
    document.getElementById('iResetBtn')?.addEventListener('click', () => {
      state.inspQuery = { search: '', month: '', circle: '', division: '', section: '', irregularity: '', sort_by: 'pred_final_bill_amount_inr', sort_dir: 'desc', page: 1, page_size: 20 };
      renderInspectionModule(submode);
    });
    document.getElementById('iPrevPage')?.addEventListener('click', () => { state.inspQuery.page--; renderInspectionModule(submode); });
    document.getElementById('iNextPage')?.addEventListener('click', () => { state.inspQuery.page++; renderInspectionModule(submode); });
    renderIcons();
  }

  function openInspectionModal(row) {
    const modal = document.getElementById('detailModal');
    document.getElementById('modalTitle').textContent = `Inspection Target ${row.consumer_id_masked}`;
    document.getElementById('modalSubtitle').textContent = `${row.inspection_date} · ${row.division} / ${row.section} · ${row.record_type}`;
    const probs = row.class_probabilities || {};
    const shap = row.shap_contributions || [];
    const maxShap = shap.length ? Math.max(...shap.map((x) => Math.abs(x.shap)), 1e-6) : 1;

    document.getElementById('modalBody').innerHTML = `
      <div class="kpi-grid" style="margin-bottom:14px;">
        <div class="card kpi-card"><div class="kpi-label">Predicted Class</div><div class="kpi-value">${irrBadge(row.pred_irregularity)}</div><div class="kpi-sub">Requires physical verification</div></div>
        <div class="card kpi-card accent-amber"><div class="kpi-label">Predicted Assessment</div><div class="kpi-value">${fmtINR(row.pred_final_bill_amount_inr)}</div><div class="kpi-sub">Estimated provisional bill</div></div>
        <div class="card kpi-card accent-emerald"><div class="kpi-label">Model Confidence</div><div class="kpi-value">${row.pred_confidence !== null ? fmtPct(row.pred_confidence * 100) : '—'}</div><div class="kpi-sub">Top-class probability</div></div>
      </div>
      <div class="card" style="margin-bottom:14px;">
        <h4 style="margin:0 0 10px;">Five-Class Probability Distribution</h4>
        ${Object.keys(probs).length ? Object.entries(probs).map(([cls, pr]) => `
          <div class="shap-bar-row">
            <span>${irrBadge(cls)}</span>
            <div class="shap-track"><div class="shap-fill" style="width:${(Number(pr || 0) * 100).toFixed(1)}%;"></div></div>
            <span class="mono num">${fmtPct(Number(pr || 0) * 100)}</span>
          </div>`).join('') : '<div style="font-size:12.5px;color:var(--text-muted);">Per-class probabilities not persisted in current parquet. Re-run ml/03_train_v2.py.</div>'}
      </div>
      <div class="card">
        <h4 style="margin:0 0 10px;">Assessment Drivers (Native LightGBM TreeSHAP)</h4>
        ${shap.length ? shap.map((sh) => `
          <div class="shap-bar-row">
            <span>${esc(sh.label)}</span>
            <div class="shap-track"><div class="shap-fill ${sh.shap < 0 ? 'neg' : ''}" style="width:${Math.min(100, (Math.abs(sh.shap) / maxShap) * 100).toFixed(1)}%;"></div></div>
            <span class="mono num">${sh.shap >= 0 ? '+' : ''}${sh.shap.toFixed(4)}</span>
          </div>`).join('') : '<div style="font-size:12.5px;color:var(--text-muted);">TreeSHAP drivers not persisted in current parquet. Re-run ml/03_train_v2.py.</div>'}
      </div>`;
    modal.classList.add('open');
  }

  // ------------------------------------------------------------------
  // 4. HOTSPOT INTELLIGENCE (Feeder Ranking, Area Ranking, Prioritization)
  // ------------------------------------------------------------------
  async function renderHotspotFeeders() {
    const data = await apiGet(`/api/hotspots/feeders?sort_by=${encodeURIComponent(state.hotspotFeederSort)}&limit=40`);
    const ws = document.getElementById('workspace');
    if (!data.data_available) {
      ws.innerHTML = `<div class="view-fade">${pageHeader('Feeder Hotspot Ranking', 'Evidence-backed feeder ranking by AT&C loss, billing efficiency, collection efficiency, and revenue gap.')}${unavailableBanner('Feeder Data Unavailable', 'Run ml/04_train_v3.py to generate feeder hotspot rankings.')}</div>`;
      return;
    }

    ws.innerHTML = `<div class="view-fade">
      ${pageHeader('Feeder Hotspot Ranking & Explainability', 'Every ranked feeder includes supporting energy/revenue figures and factual "WHY THIS IS FLAGGED" evidence.')}
      <div class="filter-bar">
        <label style="font-size:12.5px;font-weight:600;">Rank By:</label>
        <select class="select" id="hsFeederSort">
          <option value="atc_loss_pct" ${state.hotspotFeederSort === 'atc_loss_pct' ? 'selected' : ''}>Highest Predicted AT&amp;C Loss (%)</option>
          <option value="billing_eff_pct" ${state.hotspotFeederSort === 'billing_eff_pct' ? 'selected' : ''}>Lowest Billing Efficiency (%)</option>
          <option value="collection_eff_pct" ${state.hotspotFeederSort === 'collection_eff_pct' ? 'selected' : ''}>Lowest Collection Efficiency (%)</option>
          <option value="revenue_gap_inr" ${state.hotspotFeederSort === 'revenue_gap_inr' ? 'selected' : ''}>Largest Estimated Revenue Gap (₹)</option>
          <option value="energy_loss_kwh" ${state.hotspotFeederSort === 'energy_loss_kwh' ? 'selected' : ''}>Highest Energy Loss (kWh)</option>
        </select>
      </div>

      <div style="display:flex;flex-direction:column;gap:14px;">
        ${data.rows.slice(0, 20).map((r) => `
          <div class="card card-hover">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:12px;">
              <div>
                <div style="display:flex;align-items:center;gap:8px;">
                  <span class="badge badge-critical mono">#${r.rank}</span>
                  <strong style="font-size:16px;">${esc(r.feeder_name)}</strong>
                  <span class="mono" style="font-size:12px;color:var(--text-muted);">${esc(r.feeder_mask_id)}</span>
                </div>
                <div style="font-size:12px;color:var(--text-muted);margin-top:4px;">Month: ${esc(r.month)} · Circle: ${esc(r.circle)} · Division: ${esc(r.division)}</div>
              </div>
              <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
                ${statusBadge(r.explainability.severity, `AT&C ${fmtPct(r.atc_loss_pct)}`)}
                <span class="badge badge-neutral">BE ${fmtPct(r.billing_eff_pct)}</span>
                <span class="badge badge-neutral">CE ${fmtPct(r.collection_eff_pct)}</span>
                <button class="btn btn-sm btn-primary" onclick="window.TrinodeApp.openFeederModal('${esc(r.feeder_mask_id)}')">Inspect Details</button>
              </div>
            </div>
            <div class="explain-box">
              <h4>Why This Is Flagged · ${esc(r.explainability.primary_driver)}</h4>
              <ul>${r.explainability.reasons.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
            </div>
          </div>`).join('')}
      </div>
    </div>`;

    document.getElementById('hsFeederSort')?.addEventListener('change', (e) => {
      state.hotspotFeederSort = e.target.value;
      renderHotspotFeeders();
    });
    renderIcons();
  }

  async function renderHotspotAreas() {
    const recRate = state.settings.recoveryRate / 100;
    const data = await apiGet(`/api/hotspots/areas?level=${encodeURIComponent(state.hotspotAreaLevel)}&recovery_rate=${recRate}&limit=30`);
    const ws = document.getElementById('workspace');
    if (!data.data_available) {
      ws.innerHTML = `<div class="view-fade">${pageHeader('Area Hotspot Ranking', 'Rank Circles, Divisions, Sub-divisions, and Sections by expected assessment and supporting evidence.')}${unavailableBanner('Inspection Data Unavailable', 'Run ml/03_train_v2.py to generate area rankings.')}</div>`;
      return;
    }

    ws.innerHTML = `<div class="view-fade">
      ${pageHeader('Area Hotspot Ranking & Explainability', 'Multi-level vigilance ranking across Circles, Divisions, Sub-divisions, and Sections with factual evidence.')}
      <div class="filter-bar">
        <label style="font-size:12.5px;font-weight:600;">Administrative Level:</label>
        ${['circle', 'division', 'sub_division', 'section'].map((lvl) => `
          <button class="btn btn-sm ${state.hotspotAreaLevel === lvl ? 'btn-primary' : ''}" data-lvl="${lvl}">${lvl.replace('_', ' ').toUpperCase()}</button>
        `).join('')}
      </div>

      <div style="display:flex;flex-direction:column;gap:14px;">
        ${data.rows.slice(0, 15).map((r) => `
          <div class="card card-hover">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:12px;">
              <div>
                <div style="display:flex;align-items:center;gap:8px;">
                  <span class="badge badge-high mono">#${r.rank}</span>
                  <strong style="font-size:16px;">${esc(r.area_name)}</strong>
                  ${irrBadge(r.top_irregularity)}
                </div>
                <div style="font-size:12px;color:var(--text-muted);margin-top:4px;">Division: ${esc(r.parent_division)} · ${fmtNum(r.n_targets)} inspection targets</div>
              </div>
              <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;">
                <div style="text-align:right;"><div style="font-size:11px;color:var(--text-muted);">Expected Assessment</div><strong class="mono">${fmtLakhs(r.expected_assessment_lakhs)}</strong></div>
                <div style="text-align:right;"><div style="font-size:11px;color:var(--text-muted);">Per 100 Insp.</div><strong class="mono">${fmtLakhs(r.assessment_per_100_lakhs)}</strong></div>
                <div style="text-align:right;"><div style="font-size:11px;color:var(--text-muted);">Est. Recovery (${data.recovery_rate_pct}%)</div><strong class="mono" style="color:var(--emerald);">${fmtLakhs(r.est_recovery_lakhs)}</strong></div>
              </div>
            </div>
            <div class="explain-box">
              <h4>Why This Area Is Flagged</h4>
              <ul>${r.explainability.reasons.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
              <div style="font-size:11.5px;color:var(--text-muted);margin-top:6px;">${esc(r.explainability.caution)}</div>
            </div>
          </div>`).join('')}
      </div>
    </div>`;

    ws.querySelectorAll('button[data-lvl]').forEach((b) => {
      b.addEventListener('click', () => { state.hotspotAreaLevel = b.dataset.lvl; renderHotspotAreas(); });
    });
    renderIcons();
  }

  // ------------------------------------------------------------------
  // 5. REVENUE INTELLIGENCE & INSPECTION BUDGET SIMULATOR
  // ------------------------------------------------------------------
  async function renderRevenueSimulator(submode) {
    const titles = {
      'hotspot-priority': ['Inspection Prioritization Engine', 'Simulate enforcement team budgets (50, 100, 200+ inspections) to prioritize high-impact sections under explicit assumptions.'],
      'rev-assessment': ['Assessment Analysis', 'Analyze predicted provisional assessment distribution across sections and irregularity types.'],
      'rev-recovery': ['Recovery Potential Analysis', 'Distinguishing provisional assessments from realistic cash recovery under conservative/base/optimistic assumptions.'],
      'rev-simulator': ['Interactive Revenue & Vigilance Simulator', 'Model expected assessment, potential recoverable revenue, inspection cost, and uncertainty bands.'],
    };
    const [title, sub] = titles[submode] || titles['rev-simulator'];

    const ws = document.getElementById('workspace');
    ws.innerHTML = `<div class="view-fade">
      ${pageHeader(title, sub)}

      <div class="card" style="margin-bottom:18px;">
        <div class="card-header"><div><h3 class="card-title">Enforcement Budget &amp; Realization Assumptions</h3><div class="card-caption">Assessment is NOT equal to recovered revenue — adjust realization rate and unit inspection cost transparently</div></div></div>
        <div class="filter-bar" style="margin-bottom:0;">
          <div>
            <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);">Inspection Budget</label>
            <div style="display:flex;gap:6px;margin-top:4px;">
              <button class="btn btn-sm sim-preset" data-n="50">50</button>
              <button class="btn btn-sm sim-preset btn-primary" data-n="100">100</button>
              <button class="btn btn-sm sim-preset" data-n="200">200</button>
              <input class="input mono" id="simBudget" type="number" value="100" min="1" max="10000" style="width:90px;" />
            </div>
          </div>
          <div>
            <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);">Recovery Rate (%)</label>
            <input class="input mono" id="simRecovery" type="number" value="${state.settings.recoveryRate}" min="5" max="100" style="width:90px;margin-top:4px;" />
          </div>
          <div>
            <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);">Cost / Inspection (₹)</label>
            <input class="input mono" id="simCost" type="number" value="${state.settings.inspectionCost}" min="0" step="500" style="width:110px;margin-top:4px;" />
          </div>
          <div>
            <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);">Priority Strategy</label>
            <select class="select" id="simStrategy" style="margin-top:4px;">
              <option value="highest_expected_assessment">Highest Expected Assessment</option>
              <option value="confidence_weighted">Confidence-Weighted Assessment</option>
              <option value="high_severity_dt_dae">High-Severity Theft First (DT / DAE)</option>
            </select>
          </div>
          <div>
            <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);">Division Filter</label>
            <select class="select" id="simDiv" style="margin-top:4px;">${optionsHtml(state.filters.inspection_divisions, '', 'All Divisions')}</select>
          </div>
          <div style="align-self:flex-end;">
            <button class="btn btn-primary" id="runSimBtn">Run Simulation</button>
          </div>
        </div>
      </div>

      <div id="simOutput"></div>
    </div>`;

    async function runSim() {
      const out = document.getElementById('simOutput');
      out.innerHTML = '<div class="card"><div class="skeleton" style="height:180px;"></div></div>';
      const res = await apiPost('/api/simulator/revenue', {
        budget_inspections: Number(document.getElementById('simBudget').value || 100),
        recovery_rate: Number(document.getElementById('simRecovery').value || 45) / 100,
        cost_per_inspection_inr: Number(document.getElementById('simCost').value || 2500),
        strategy: document.getElementById('simStrategy').value,
        division: document.getElementById('simDiv').value,
      });

      if (!res.data_available) {
        out.innerHTML = unavailableBanner('Inspection Predictions Unavailable', 'Run ml/03_train_v2.py to enable live budget simulation on real predictions.');
        return;
      }
      const r = res.results;
      const a = res.assumptions;
      out.innerHTML = `
        <div class="kpi-grid">
          <div class="card kpi-card accent-amber"><div class="kpi-label">Expected Assessment</div><div class="kpi-value">${fmtLakhs(r.expected_assessment_lakhs)}</div><div class="kpi-sub">Avg ${fmtINR(r.avg_assessment_per_inspection_inr)} / inspection</div></div>
          <div class="card kpi-card accent-emerald"><div class="kpi-label">Potential Recovery (${a.recovery_rate_pct}%)</div><div class="kpi-value">${fmtLakhs(r.potential_recovery_lakhs)}</div><div class="kpi-sub">Band (${a.recovery_band_pct[0]}%–${a.recovery_band_pct[1]}%): ${fmtLakhs(r.recovery_low_lakhs)} – ${fmtLakhs(r.recovery_high_lakhs)}</div></div>
          <div class="card kpi-card"><div class="kpi-label">Inspection Cost</div><div class="kpi-value">${fmtLakhs(r.total_inspection_cost_lakhs)}</div><div class="kpi-sub">${fmtNum(a.budget_inspections)} inspections × ${fmtINR(a.cost_per_inspection_inr)}</div></div>
          <div class="card kpi-card accent-orange"><div class="kpi-label">Net Potential Benefit</div><div class="kpi-value">${fmtLakhs(r.net_potential_benefit_lakhs)}</div><div class="kpi-sub">Recovery / Cost: ${r.recovery_to_cost_ratio !== null ? `${r.recovery_to_cost_ratio}x` : '—'}</div></div>
        </div>

        <div class="explain-box" style="margin-bottom:18px;border-left-color:var(--amber);">
          <h4 style="color:var(--amber);">Explicit Financial Assumption Disclaimer</h4>
          <div style="font-size:12.5px;color:var(--text-secondary);">${esc(a.disclaimer)}</div>
        </div>

        <div class="card">
          <div class="card-header"><div><h3 class="card-title">Recommended Section Dispatch Allocation</h3><div class="card-caption">Top sections selected within the ${fmtNum(a.budget_inspections)}-inspection budget</div></div></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Section</th><th>Division</th><th class="num">Recommended Insp.</th><th>Top Class</th><th class="num">Expected Assessment</th><th class="num">Est. Recovery</th><th class="num">Avg Confidence</th></tr></thead>
              <tbody>
                ${res.recommended_sections.map((s) => `
                  <tr>
                    <td><strong>${esc(s.section)}</strong></td>
                    <td>${esc(s.division)}</td>
                    <td class="num mono">${fmtNum(s.recommended_inspections)}</td>
                    <td>${irrBadge(s.top_irregularity)}</td>
                    <td class="num mono">${fmtLakhs(s.expected_assessment_lakhs)}</td>
                    <td class="num mono" style="color:var(--emerald);">${fmtLakhs(s.est_recovery_lakhs)}</td>
                    <td class="num mono">${s.avg_confidence !== null ? fmtPct(s.avg_confidence * 100) : '—'}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>`;
    }

    ws.querySelectorAll('.sim-preset').forEach((btn) => {
      btn.addEventListener('click', () => {
        ws.querySelectorAll('.sim-preset').forEach((b) => b.classList.remove('btn-primary'));
        btn.classList.add('btn-primary');
        document.getElementById('simBudget').value = btn.dataset.n;
        runSim();
      });
    });
    document.getElementById('runSimBtn')?.addEventListener('click', runSim);
    renderIcons();
    runSim();
  }

  // ------------------------------------------------------------------
  // 6. REPORTS & AUDIT (Monthly, Feeder, Area, Export Center)
  // ------------------------------------------------------------------
  async function renderReportsModule(submode) {
    const defaultTypes = {
      'rep-monthly': 'monthly_feeder_audit',
      'rep-feeder': 'top_15_feeders',
      'rep-area': 'top_15_areas',
      'rep-export': state.reportState.type || 'monthly_feeder_audit',
    };
    if (submode !== 'rep-export') state.reportState.type = defaultTypes[submode];

    const r = state.reportState;
    const qs = new URLSearchParams({ type: r.type, month: r.month, circle: r.circle, division: r.division, section: r.section }).toString();
    const data = await apiGet(`/api/reports/summary?${qs}`);

    const reportCatalog = [
      ['monthly_feeder_audit', '1. Monthly Feeder Energy Audit'],
      ['circle_atc', '2. Circle-Wise AT&C Loss'],
      ['division_atc', '3. Division-Wise AT&C Loss'],
      ['subdivision_performance', '4. Sub-Division-Wise Performance'],
      ['section_inspections', '5. Section-Wise Inspection Analysis'],
      ['top_15_feeders', '6. Top 15 High-Loss Feeders'],
      ['top_15_areas', '7. Top 15 High-Priority Inspection Areas'],
      ['irregularity_distribution', '8. Irregularity Distribution (5 Classes)'],
    ];

    const ws = document.getElementById('workspace');
    ws.innerHTML = `<div class="view-fade">
      ${pageHeader('Aggregated Audit Reports (Read-Only)', 'In-app aggregated utility summaries with explicit predicted vs historical labeling. Bulk data downloads are disabled to protect confidential utility records.')}

      <div class="filter-bar">
        <select class="select" id="repType" style="min-width:250px;">
          ${reportCatalog.map(([val, lbl]) => `<option value="${val}" ${r.type === val ? 'selected' : ''}>${lbl}</option>`).join('')}
        </select>
        <select class="select" id="repMonth">${optionsHtml(state.filters.feeder_months, r.month, 'All Months')}</select>
        <select class="select" id="repCircle">${optionsHtml(state.filters.feeder_circles.length ? state.filters.feeder_circles : state.filters.inspection_circles, r.circle, 'All Circles')}</select>
        <select class="select" id="repDiv">${optionsHtml(state.filters.inspection_divisions.length ? state.filters.inspection_divisions : state.filters.feeder_divisions, r.division, 'All Divisions')}</select>
        <button class="btn btn-primary btn-sm" id="repRunBtn">View Summary</button>
      </div>

      <div class="card" style="margin-bottom:18px;">
        <div class="card-header">
          <div>
            <h3 class="card-title">${esc(data.title)}</h3>
            <div class="card-caption">${data.data_available ? `Showing aggregated summary (${fmtNum(data.total)} groups)` : 'Artifact unavailable'}</div>
          </div>
          <span class="badge badge-neutral">Read-Only · Data Extraction Disabled</span>
        </div>
        ${!data.data_available ? unavailableBanner('Report Data Unavailable', 'Required prediction parquet files were not found in S3_OUT_DIR.') : `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr>${data.columns.map((c) => `<th>${esc(c.replace(/_/g, ' '))}</th>`).join('')}</tr></thead>
              <tbody>
                ${data.rows.slice(0, 40).map((row) => `
                  <tr>${data.columns.map((c) => {
                    const v = row[c];
                    if (v === null || v === undefined) return '<td>—</td>';
                    if (typeof v === 'number') return `<td class="num mono">${fmtNum(v, 2)}</td>`;
                    return `<td>${esc(v)}</td>`;
                  }).join('')}</tr>`).join('')}
              </tbody>
            </table>
          </div>`}
      </div>
    </div>`;

    document.getElementById('repRunBtn')?.addEventListener('click', () => {
      state.reportState.type = document.getElementById('repType').value;
      state.reportState.month = document.getElementById('repMonth').value;
      state.reportState.circle = document.getElementById('repCircle').value;
      state.reportState.division = document.getElementById('repDiv').value;
      renderReportsModule('rep-export');
    });
    renderIcons();
  }

  // ------------------------------------------------------------------
  // 7. MODEL PERFORMANCE & EXPLAINABILITY (Zero Hardcoded Metrics)
  // ------------------------------------------------------------------
  async function renderModelModule(submode) {
    const data = await apiGet('/api/model/performance');
    const ws = document.getElementById('workspace');
    const titleMap = {
      'model-accuracy': 'Model Performance & Validation Summary',
      'model-classification': 'Inspection Classification Metrics & Confusion Matrix',
      'model-regression': 'Feeder & Assessment Regression Metrics',
      'model-explainability': 'Global Model Explainability (Native TreeSHAP)',
    };

    const f = data.feeder;
    const ins = data.inspection;

    ws.innerHTML = `<div class="view-fade">
      ${pageHeader(titleMap[submode] || 'Model Performance', 'Actual out-of-sample validation metrics computed on the 70/15/15 unseen feeder & consumer splits. Never hardcoded or fabricated.')}

      ${!data.evaluation_available ? unavailableBanner(
        'Validation Evaluation Artifact Not Yet Calculated',
        'model_evaluation.json was not found in S3_OUT_DIR. Run ml/03_train_v2.py and ml/04_train_v3.py to persist real validation MAE, RMSE, R², Macro-F1, Confusion Matrix, and TreeSHAP importances.'
      ) : `
        ${f ? `
          <div class="card" style="margin-bottom:18px;">
            <div class="card-header"><div><h3 class="card-title">Task 3b: Feeder Energy &amp; AT&amp;C Loss (${esc(f.model)})</h3><div class="card-caption">Split: ${esc(f.split)} · Val rows: ${fmtNum(f.val_rows)} · S1 Match: ${fmtPct(f.s1_val_match_pct)}</div></div></div>
            <div class="kpi-grid" style="margin-bottom:0;">
              <div class="card kpi-card"><div class="kpi-label">Feeder WAPE</div><div class="kpi-value mono">${f.wape}</div><div class="kpi-sub">R² = ${f.r2}</div></div>
              <div class="card kpi-card accent-emerald"><div class="kpi-label">Energy MAE / RMSE</div><div class="kpi-value mono" style="font-size:20px;">${fmtNum(f.mae_kwh, 0)} / ${fmtNum(f.rmse_kwh, 0)}</div><div class="kpi-sub">kWh error on unseen feeders</div></div>
              <div class="card kpi-card accent-amber"><div class="kpi-label">Billing / Coll Eff MAE</div><div class="kpi-value mono" style="font-size:22px;">${f.billing_eff_mae_pts} / ${f.collection_eff_mae_pts}</div><div class="kpi-sub">Percentage points error</div></div>
              <div class="card kpi-card accent-burgundy"><div class="kpi-label">AT&amp;C Loss Error &amp; Rank</div><div class="kpi-value mono" style="font-size:22px;">${f.atc_loss_mae_pts} pts</div><div class="kpi-sub">Spearman ρ: ${f.ranking_spearman} · Top-20% Overlap: ${fmtPct(f.top20_hotspot_precision * 100)}</div></div>
            </div>
          </div>` : ''}

        ${ins ? `
          <div class="grid-2">
            <div class="card">
              <div class="card-header"><div><h3 class="card-title">Task 3a: Inspection Classification</h3><div class="card-caption">Accuracy: ${fmtPct(ins.accuracy * 100)} · Macro-F1: ${ins.macro_f1} · Weighted-F1: ${ins.weighted_f1}</div></div></div>
              <div class="table-wrap">
                <table class="data-table">
                  <thead><tr><th>Class</th><th class="num">Precision</th><th class="num">Recall</th><th class="num">F1-Score</th><th class="num">Support</th></tr></thead>
                  <tbody>
                    ${ins.per_class.map((c) => `
                      <tr>
                        <td>${irrBadge(c.class)}</td>
                        <td class="num mono">${c.precision.toFixed(4)}</td>
                        <td class="num mono">${c.recall.toFixed(4)}</td>
                        <td class="num mono">${c.f1.toFixed(4)}</td>
                        <td class="num mono">${fmtNum(c.support)}</td>
                      </tr>`).join('')}
                  </tbody>
                </table>
              </div>
            </div>

            <div class="card">
              <div class="card-header"><div><h3 class="card-title">Validation Confusion Matrix</h3><div class="card-caption">Rows = Actual Class, Columns = Predicted Class</div></div></div>
              <div class="table-wrap">
                <table class="data-table cm-table">
                  <thead><tr><th>Actual \\ Pred</th>${ins.confusion_matrix.labels.map((l) => `<th class="mono">${esc(l)}</th>`).join('')}</tr></thead>
                  <tbody>
                    ${ins.confusion_matrix.matrix.map((row, ri) => `
                      <tr>
                        <th class="mono">${esc(ins.confusion_matrix.labels[ri])}</th>
                        ${row.map((val, ci) => `<td class="mono ${ri === ci ? 'cm-diag' : ''}">${fmtNum(val)}</td>`).join('')}
                      </tr>`).join('')}
                  </tbody>
                </table>
              </div>
            </div>
          </div>

          <div class="card" style="margin-bottom:18px;">
            <div class="card-header"><div><h3 class="card-title">Assessment Regression Validation</h3><div class="card-caption">MAE: ${fmtINR(ins.assessment.mae_inr)} · RMSE: ${fmtINR(ins.assessment.rmse_inr)} · R²: ${ins.assessment.r2} · WAPE: ${ins.assessment.wape}</div></div></div>
            <div style="display:flex;gap:14px;flex-wrap:wrap;">
              ${Object.entries(ins.assessment.error_quantiles_inr || {}).map(([q, v]) => `
                <div class="badge badge-neutral mono">${esc(q.toUpperCase())} Abs Error: ${fmtINR(v)}</div>
              `).join('')}
            </div>
          </div>` : ''}

        <div class="grid-2">
          ${f && f.global_shap_importance ? `<div class="card"><h3 class="card-title" style="margin-bottom:10px;">Feeder Model Global TreeSHAP</h3><div class="chart-box"><canvas id="chartFeederShap"></canvas></div></div>` : ''}
          ${ins && ins.assessment && ins.assessment.global_shap_importance ? `<div class="card"><h3 class="card-title" style="margin-bottom:10px;">Assessment Model Global TreeSHAP</h3><div class="chart-box"><canvas id="chartInspShap"></canvas></div></div>` : ''}
        </div>
      `}

      <div class="card" style="margin-top:18px;">
        <div class="card-header"><div><h3 class="card-title">Model Limitations &amp; Responsible AI Safeguards</h3><div class="card-caption">Transparent disclosure for utility regulators and audit teams</div></div></div>
        <div class="grid-2" style="margin-bottom:0;">
          ${data.limitations.map((l) => `
            <div class="explain-box" style="margin-top:0;">
              <h4>${esc(l.title)}</h4>
              <div style="font-size:12.5px;color:var(--text-secondary);">${esc(l.detail)}</div>
            </div>`).join('')}
        </div>
      </div>
    </div>`;

    const p = window.TrinodeCharts.palette();
    if (f && f.global_shap_importance) {
      const top = f.global_shap_importance.slice(0, 10);
      window.TrinodeCharts.create('chartFeederShap', {
        type: 'bar',
        data: { labels: top.map((x) => x.feature), datasets: [{ label: 'Mean |SHAP|', data: top.map((x) => x.mean_abs_shap), backgroundColor: p.forest, borderRadius: 4 }] },
        options: { indexAxis: 'y', plugins: { legend: { display: false } } },
      });
    }
    if (ins && ins.assessment && ins.assessment.global_shap_importance) {
      const top = ins.assessment.global_shap_importance.slice(0, 10);
      window.TrinodeCharts.create('chartInspShap', {
        type: 'bar',
        data: { labels: top.map((x) => x.feature), datasets: [{ label: 'Mean |SHAP|', data: top.map((x) => x.mean_abs_shap), backgroundColor: p.terracotta, borderRadius: 4 }] },
        options: { indexAxis: 'y', plugins: { legend: { display: false } } },
      });
    }
    renderIcons();
  }

  // ------------------------------------------------------------------
  // 8. DATA MANAGEMENT (Overview, Quality, Missingness, History & Audit)
  // ------------------------------------------------------------------
  async function renderDataModule(submode) {
    const data = await apiGet('/api/data/status');
    const dq = data.quality;
    const ws = document.getElementById('workspace');

    ws.innerHTML = `<div class="view-fade">
      ${pageHeader('Data Management, Quality & Audit Trail', `Artifact directory: ${data.out_dir} (strictly excluded from git to protect confidential utility datasets).`, `
        <button class="btn btn-primary btn-sm" onclick="window.TrinodeApp.refreshData()">Refresh Artifacts</button>
      `)}

      <div class="card" style="margin-bottom:18px;">
        <div class="card-header"><div><h3 class="card-title">Local Artifact Status</h3><div class="card-caption">Engine: ${data.duckdb_installed ? 'DuckDB + Pandas' : 'Pandas + PyArrow'} · Last loaded: ${esc(data.last_loaded || 'Not loaded')}</div></div></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Artifact File</th><th>Status</th><th class="num">Rows</th><th>Extended Columns</th></tr></thead>
            <tbody>
              ${Object.entries(data.artifacts).map(([name, info]) => `
                <tr>
                  <td class="mono">${esc(name)}</td>
                  <td>${info.exists ? statusBadge('normal', 'Available') : statusBadge('elevated', 'Not Found')}</td>
                  <td class="num mono">${info.rows !== undefined ? fmtNum(info.rows) : '—'}</td>
                  <td style="font-size:12px;color:var(--text-secondary);">
                    ${info.has_revenue_cols !== undefined ? `Revenue: ${info.has_revenue_cols ? 'Yes' : 'Re-run v3'} · SHAP: ${info.has_shap_cols ? 'Yes' : 'Re-run v3'}` : ''}
                    ${info.has_confidence_cols !== undefined ? `Confidence: ${info.has_confidence_cols ? 'Yes' : 'Re-run v2'} · SHAP: ${info.has_shap_cols ? 'Yes' : 'Re-run v2'}` : ''}
                  </td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>
      </div>

      ${dq ? `
        <div class="grid-2">
          <div class="card">
            <h3 class="card-title" style="margin-bottom:10px;">Feeder Dataset Missingness (Train)</h3>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Column</th><th>Type</th><th class="num">Missing</th><th class="num">Missing %</th></tr></thead>
                <tbody>${(dq.feeder?.missingness_train || []).map((m) => `<tr><td class="mono">${esc(m.column)}</td><td class="mono">${esc(m.dtype)}</td><td class="num mono">${fmtNum(m.missing_count)}</td><td class="num">${fmtPct(m.missing_pct)}</td></tr>`).join('')}</tbody>
              </table>
            </div>
          </div>
          <div class="card">
            <h3 class="card-title" style="margin-bottom:10px;">Inspection Dataset Missingness (Train)</h3>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Column</th><th>Type</th><th class="num">Missing</th><th class="num">Missing %</th></tr></thead>
                <tbody>${(dq.inspection?.missingness_train || []).map((m) => `<tr><td class="mono">${esc(m.column)}</td><td class="mono">${esc(m.dtype)}</td><td class="num mono">${fmtNum(m.missing_count)}</td><td class="num">${fmtPct(m.missing_pct)}</td></tr>`).join('')}</tbody>
              </table>
            </div>
          </div>
        </div>` : ''}

      <div class="grid-2">
        <div class="card">
          <h3 class="card-title" style="margin-bottom:10px;">Prediction Run History</h3>
          ${data.prediction_history.length ? `
            <div class="table-wrap"><table class="data-table">
              <thead><tr><th>Timestamp</th><th>Task</th><th>Script</th><th class="num">Rows</th></tr></thead>
              <tbody>${data.prediction_history.map((h) => `<tr><td class="mono" style="font-size:11.5px;">${esc(h.timestamp)}</td><td>${esc(h.task)}</td><td class="mono">${esc(h.script)}</td><td class="num mono">${fmtNum(h.rows_predicted)}</td></tr>`).join('')}</tbody>
            </table></div>` : '<div style="color:var(--text-muted);font-size:13px;">No prediction runs logged yet in prediction_history.jsonl.</div>'}
        </div>

        <div class="card">
          <h3 class="card-title" style="margin-bottom:10px;">Platform Audit Log (Exports, Simulations, Refreshes)</h3>
          ${data.audit_log.length ? `
            <div class="table-wrap"><table class="data-table">
              <thead><tr><th>Timestamp</th><th>Action</th><th>Details</th></tr></thead>
              <tbody>${data.audit_log.map((a) => `<tr><td class="mono" style="font-size:11.5px;">${esc(a.timestamp)}</td><td><span class="badge badge-neutral mono">${esc(a.action)}</span></td><td class="mono" style="font-size:11px;">${esc(JSON.stringify(a.details))}</td></tr>`).join('')}</tbody>
            </table></div>` : '<div style="color:var(--text-muted);font-size:13px;">No audit events recorded yet.</div>'}
        </div>
      </div>
    </div>`;
    renderIcons();
  }

  // ------------------------------------------------------------------
  // 9. SETTINGS
  // ------------------------------------------------------------------
  function renderSettings() {
    const ws = document.getElementById('workspace');
    ws.innerHTML = `<div class="view-fade">
      ${pageHeader('Platform Settings & Assumptions', 'Configure default recovery realization assumptions, inspection cost parameters, and display theme.')}
      <div class="grid-2">
        <div class="card">
          <h3 class="card-title" style="margin-bottom:14px;">Financial &amp; Simulation Defaults</h3>
          <div style="display:flex;flex-direction:column;gap:14px;">
            <div>
              <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Default Assessment Recovery Realization Rate (%)</label>
              <input class="input mono" id="setRecRate" type="number" min="5" max="100" value="${state.settings.recoveryRate}" />
            </div>
            <div>
              <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Default Cost per Field Inspection (₹)</label>
              <input class="input mono" id="setInspCost" type="number" min="0" step="250" value="${state.settings.inspectionCost}" />
            </div>
            <div>
              <button class="btn btn-primary" id="saveSettingsBtn">Save Preferences</button>
              <span id="settingsSavedMsg" style="margin-left:10px;font-size:12.5px;color:var(--emerald);display:none;">Saved!</span>
            </div>
          </div>
        </div>

        <div class="card">
          <h3 class="card-title" style="margin-bottom:14px;">Appearance &amp; Responsible AI Governance</h3>
          <p style="font-size:13px;color:var(--text-secondary);margin-top:0;">Switch between Editorial Warm Ivory (Light) and Deep Pine-Charcoal (Dark) modes.</p>
          <button class="btn" id="settingsThemeBtn">Toggle Light / Dark Mode</button>
          <div class="explain-box" style="margin-top:16px;">
            <h4>Data Security &amp; Regulatory Compliance</h4>
            <ul>
              <li>Trained model weights, raw datasets, and prediction parquets are strictly excluded via <code>.gitignore</code>.</li>
              <li>Consumer identifiers are masked (<code>***XXXX</code>) across all API responses and exports.</li>
              <li>AI predictions never trigger automated billing penalties; human inspection verification is mandatory.</li>
            </ul>
          </div>
        </div>
      </div>
    </div>`;

    document.getElementById('saveSettingsBtn')?.addEventListener('click', () => {
      state.settings.recoveryRate = Math.max(5, Math.min(100, Number(document.getElementById('setRecRate').value || 45)));
      state.settings.inspectionCost = Math.max(0, Number(document.getElementById('setInspCost').value || 2500));
      localStorage.setItem('trinode_recovery_rate', String(state.settings.recoveryRate));
      localStorage.setItem('trinode_insp_cost', String(state.settings.inspectionCost));
      const msg = document.getElementById('settingsSavedMsg');
      msg.style.display = 'inline';
      setTimeout(() => { msg.style.display = 'none'; }, 2000);
    });
    document.getElementById('settingsThemeBtn')?.addEventListener('click', toggleTheme);
    renderIcons();
  }

  // ------------------------------------------------------------------
  // LIVE PREDICTOR (Interactive Custom Input -> Real Trained Models)
  // ------------------------------------------------------------------
  async function renderLivePredictor() {
    const st = await apiGet('/api/predict/status');
    const ws = document.getElementById('workspace');
    const tab = state.predictorTab || 'feeder';
    const fo = st.feeder_options || {};
    const io = st.inspection_options || {};

    ws.innerHTML = `<div class="view-fade">
      ${pageHeader(
        'Live AI Prediction Lab',
        'Provide custom feeder or inspection inputs to run real-time predictions using the trained LightGBM + CatBoost GPU ensembles with instant TreeSHAP explanations.'
      )}

      <div class="filter-bar">
        <button class="btn ${tab === 'feeder' ? 'btn-primary' : ''}" id="tabPredFeeder">Feeder Energy &amp; AT&amp;C Predictor</button>
        <button class="btn ${tab === 'inspection' ? 'btn-primary' : ''}" id="tabPredInsp">Inspection &amp; Assessment Predictor</button>
        <span class="badge ${tab === 'feeder' ? (st.feeder_model_ready ? 'badge-normal' : 'badge-elevated') : (st.inspection_model_ready ? 'badge-normal' : 'badge-elevated')}" style="margin-left:auto;">
          ${tab === 'feeder' ? (st.feeder_model_ready ? 'Feeder v3 Ensemble Ready' : 'Run ml/04_train_v3.py') : (st.inspection_model_ready ? 'Inspection v2 Ensemble Ready' : 'Run ml/03_train_v2.py')}
        </span>
      </div>

      ${tab === 'feeder' ? `
        <div class="grid-12">
          <div class="card">
            <div class="card-header">
              <div><h3 class="card-title">Feeder Input Parameters</h3><div class="card-caption">Enter monthly feeder readings or pre-fill from a real test feeder</div></div>
              <button class="btn btn-sm" id="loadSampleFeederBtn">Load Test Sample</button>
            </div>
            <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;">
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Feeder Name</label>
                <input class="input" id="pfName" style="width:100%;" value="11KV_RURAL_FEEDER" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Feeder Code / ID</label>
                <input class="input mono" id="pfCode" style="width:100%;" value="${esc((fo.feeder_prefixes && fo.feeder_prefixes[0]) || 'FDR_')}0001" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Month</label>
                <input class="input mono" id="pfMonth" type="month" style="width:100%;" value="2026-07" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Monthly Input Energy (kWh)</label>
                <input class="input mono" id="pfInputKwh" type="number" min="1" step="1000" style="width:100%;" value="250000" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Circle</label>
                <select class="select" id="pfCircle" style="width:100%;">${optionsHtml(fo.circles || [], '', 'UNMATCHED / Select Circle')}</select>
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Division</label>
                <select class="select" id="pfDivision" style="width:100%;">${optionsHtml(fo.divisions || [], '', 'UNMATCHED / Select Division')}</select>
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Substation</label>
                <select class="select" id="pfSubstation" style="width:100%;">${optionsHtml(fo.substations || [], '', 'UNMATCHED / Select Substation')}</select>
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Feeder Avg Monthly Input (kWh)</label>
                <input class="input mono" id="pfMeanKwh" type="number" min="1" step="1000" style="width:100%;" value="240000" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">S1 Zero-Reading Rate (0–1, optional)</label>
                <input class="input mono" id="pfZeroRate" type="number" min="0" max="1" step="0.01" style="width:100%;" placeholder="e.g. 0.05" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">S1 15-Min Energy Sum (kWh, optional)</label>
                <input class="input mono" id="pfS1Sum" type="number" min="0" step="1000" style="width:100%;" placeholder="Optional" />
              </div>
            </div>
            <div style="margin-top:16px;">
              <button class="btn btn-primary" id="runFeederPredBtn" style="width:100%;justify-content:center;">Predict Feeder Energy, Revenue &amp; AT&amp;C Loss</button>
            </div>
          </div>

          <div class="card" id="feederPredResult">
            <div class="empty-state" style="padding:28px 18px;">
              <h3>Ready for Live Feeder Prediction</h3>
              <p>Fill in the feeder parameters on the left (or click <strong>Load Test Sample</strong>) and click <strong>Predict</strong> to run the trained v3 LightGBM + CatBoost ensemble.</p>
            </div>
          </div>
        </div>
      ` : `
        <div class="grid-12">
          <div class="card">
            <div class="card-header">
              <div><h3 class="card-title">Inspection Input Parameters</h3><div class="card-caption">Enter area &amp; inspection schedule details to predict irregularity &amp; assessment</div></div>
              <button class="btn btn-sm" id="loadSampleInspBtn">Load Test Sample</button>
            </div>
            <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;">
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Inspection Date</label>
                <input class="input mono" id="piDate" type="date" style="width:100%;" value="2026-07-15" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Circle</label>
                <select class="select" id="piCircle" style="width:100%;">${optionsHtml(io.circles || [], '', 'Select Circle')}</select>
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Division</label>
                <select class="select" id="piDivision" style="width:100%;">${optionsHtml(io.divisions || [], '', 'Select Division')}</select>
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Sub-Division</label>
                <select class="select" id="piSubDiv" style="width:100%;">${optionsHtml(io.sub_divisions || [], '', 'Select Sub-Division')}</select>
              </div>
              <div style="grid-column:span 2;">
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Section</label>
                <select class="select" id="piSection" style="width:100%;">${optionsHtml(io.sections || [], '', 'Select Section')}</select>
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Section Daily Inspections</label>
                <input class="input mono" id="piSecDay" type="number" min="1" style="width:100%;" value="4" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Section Monthly Inspections</label>
                <input class="input mono" id="piSecMon" type="number" min="1" style="width:100%;" value="30" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Division Monthly Inspections</label>
                <input class="input mono" id="piDivMon" type="number" min="1" style="width:100%;" value="150" />
              </div>
              <div>
                <label style="display:block;font-size:11.5px;font-weight:600;margin-bottom:4px;">Consumer Repeat Count</label>
                <input class="input mono" id="piConsCnt" type="number" min="1" style="width:100%;" value="1" />
              </div>
            </div>
            <div style="margin-top:16px;">
              <button class="btn btn-primary" id="runInspPredBtn" style="width:100%;justify-content:center;">Predict Irregularity Class &amp; Assessment (₹)</button>
            </div>
          </div>

          <div class="card" id="inspPredResult">
            <div class="empty-state" style="padding:28px 18px;">
              <h3>Ready for Live Inspection Prediction</h3>
              <p>Select an area and date on the left (or click <strong>Load Test Sample</strong>) and click <strong>Predict</strong> to get 5-class probabilities and estimated assessment.</p>
            </div>
          </div>
        </div>
      `}
    </div>`;

    document.getElementById('tabPredFeeder')?.addEventListener('click', () => { state.predictorTab = 'feeder'; renderLivePredictor(); });
    document.getElementById('tabPredInsp')?.addEventListener('click', () => { state.predictorTab = 'inspection'; renderLivePredictor(); });

    document.getElementById('loadSampleFeederBtn')?.addEventListener('click', async () => {
      const res = await apiGet('/api/feeders?page=1&page_size=1');
      if (res.rows && res.rows.length) {
        const s = res.rows[0];
        document.getElementById('pfName').value = s.feeder_name;
        document.getElementById('pfCode').value = s.feeder_mask_id;
        document.getElementById('pfMonth').value = String(s.month).slice(0, 7);
        document.getElementById('pfInputKwh').value = s.input_energy_kwh;
        document.getElementById('pfMeanKwh').value = s.input_energy_kwh;
        document.getElementById('pfCircle').value = s.circle;
        document.getElementById('pfDivision').value = s.division;
        document.getElementById('pfSubstation').value = s.substation;
      }
    });

    document.getElementById('runFeederPredBtn')?.addEventListener('click', async () => {
      const box = document.getElementById('feederPredResult');
      box.innerHTML = '<div class="skeleton" style="height:260px;"></div>';
      const res = await apiPost('/api/predict/feeder', {
        feeder_name: document.getElementById('pfName').value,
        feeder_mask_id: document.getElementById('pfCode').value,
        month: document.getElementById('pfMonth').value,
        input_energy_kwh: Number(document.getElementById('pfInputKwh').value || 100000),
        feeder_inp_mean: Number(document.getElementById('pfMeanKwh').value || 100000),
        circle: document.getElementById('pfCircle').value || 'UNMATCHED',
        division: document.getElementById('pfDivision').value || 'UNMATCHED',
        substation: document.getElementById('pfSubstation').value || 'UNMATCHED',
        s1_zero_rate: document.getElementById('pfZeroRate').value,
        s1_kwh_sum: document.getElementById('pfS1Sum').value,
      });
      if (!res.model_ready) {
        box.innerHTML = unavailableBanner('Feeder Model Bundle Missing', res.error || 'Run ml/04_train_v3.py first.');
        return;
      }
      const pr = res.prediction;
      const shap = res.shap_contributions || [];
      const maxS = shap.length ? Math.max(...shap.map((x) => Math.abs(x.shap)), 1e-6) : 1;
      box.innerHTML = `
        <div class="card-header">
          <div><h3 class="card-title">Live Prediction Result</h3><div class="card-caption">Primary Driver: ${esc(pr.primary_driver)}</div></div>
          ${statusBadge(pr.severity, `AT&C Loss ${fmtPct(pr.atc_loss_pct)}`)}
        </div>
        <div class="kpi-grid" style="grid-template-columns:repeat(2,1fr);margin-bottom:14px;">
          <div class="card kpi-card accent-emerald"><div class="kpi-label">Pred Billed Energy</div><div class="kpi-value" style="font-size:22px;">${fmtNum(pr.pred_billed_energy_kwh, 0)} kWh</div><div class="kpi-sub">Billing Eff: ${fmtPct(pr.billing_eff_pct)}</div></div>
          <div class="card kpi-card accent-burgundy"><div class="kpi-label">Energy Loss</div><div class="kpi-value" style="font-size:22px;">${fmtNum(pr.energy_loss_kwh, 0)} kWh</div><div class="kpi-sub">Collection Eff: ${fmtPct(pr.collection_eff_pct)}</div></div>
          <div class="card kpi-card accent-amber"><div class="kpi-label">Pred Billed / Collected</div><div class="kpi-value" style="font-size:18px;">${fmtINR(pr.pred_amount_billed_inr)}</div><div class="kpi-sub">Collected: ${fmtINR(pr.pred_amount_collected_inr)}</div></div>
          <div class="card kpi-card accent-orange"><div class="kpi-label">Estimated Revenue Gap</div><div class="kpi-value" style="font-size:22px;">${fmtINR(pr.revenue_gap_inr)}</div><div class="kpi-sub">Billed minus Collected</div></div>
        </div>
        <h4 style="margin:0 0 8px;font-size:12.5px;text-transform:uppercase;color:var(--text-muted);">Live Native TreeSHAP Attribution</h4>
        ${shap.map((sh) => `
          <div class="shap-bar-row">
            <span>${esc(sh.label)}</span>
            <div class="shap-track"><div class="shap-fill ${sh.shap < 0 ? 'neg' : ''}" style="width:${Math.min(100, (Math.abs(sh.shap) / maxS) * 100).toFixed(1)}%;"></div></div>
            <span class="mono num">${sh.shap >= 0 ? '+' : ''}${sh.shap.toFixed(4)}</span>
          </div>`).join('')}`;
    });

    document.getElementById('loadSampleInspBtn')?.addEventListener('click', async () => {
      const res = await apiGet('/api/inspections/list?page=1&page_size=1');
      if (res.rows && res.rows.length) {
        const s = res.rows[0];
        document.getElementById('piDate').value = String(s.inspection_date).slice(0, 10);
        document.getElementById('piCircle').value = s.circle_name;
        document.getElementById('piDivision').value = s.division;
        document.getElementById('piSubDiv').value = s.sub_division;
        document.getElementById('piSection').value = s.section;
      }
    });

    document.getElementById('runInspPredBtn')?.addEventListener('click', async () => {
      const box = document.getElementById('inspPredResult');
      box.innerHTML = '<div class="skeleton" style="height:260px;"></div>';
      const res = await apiPost('/api/predict/inspection', {
        inspection_date: document.getElementById('piDate').value,
        circle_name: document.getElementById('piCircle').value || 'MISSING',
        division: document.getElementById('piDivision').value || 'MISSING',
        sub_division: document.getElementById('piSubDiv').value || 'MISSING',
        section: document.getElementById('piSection').value || 'MISSING',
        sec_day_insp: Number(document.getElementById('piSecDay').value || 3),
        sec_mon_insp: Number(document.getElementById('piSecMon').value || 25),
        div_mon_insp: Number(document.getElementById('piDivMon').value || 120),
        consumer_insp_count: Number(document.getElementById('piConsCnt').value || 1),
      });
      if (!res.model_ready) {
        box.innerHTML = unavailableBanner('Inspection Model Bundle Missing', res.error || 'Run ml/03_train_v2.py first.');
        return;
      }
      const pr = res.prediction;
      const shap = res.shap_contributions || [];
      const maxS = shap.length ? Math.max(...shap.map((x) => Math.abs(x.shap)), 1e-6) : 1;
      box.innerHTML = `
        <div class="card-header">
          <div><h3 class="card-title">Live Inspection Prediction</h3><div class="card-caption">${esc(pr.irregularity_description)}</div></div>
          ${irrBadge(pr.pred_irregularity)}
        </div>
        <div class="kpi-grid" style="grid-template-columns:repeat(2,1fr);margin-bottom:14px;">
          <div class="card kpi-card accent-amber"><div class="kpi-label">Predicted Assessment</div><div class="kpi-value" style="font-size:24px;">${fmtINR(pr.pred_final_bill_amount_inr)}</div><div class="kpi-sub">Estimated provisional bill</div></div>
          <div class="card kpi-card accent-emerald"><div class="kpi-label">Model Confidence</div><div class="kpi-value" style="font-size:24px;">${fmtPct(pr.pred_confidence * 100)}</div><div class="kpi-sub">Top-class probability</div></div>
        </div>
        <h4 style="margin:0 0 8px;font-size:12px;text-transform:uppercase;color:var(--text-muted);">Five-Class Probability Breakdown</h4>
        ${pr.class_probabilities.map((cp) => `
          <div class="shap-bar-row">
            <span>${irrBadge(cp.class)}</span>
            <div class="shap-track"><div class="shap-fill" style="width:${(cp.probability * 100).toFixed(1)}%;"></div></div>
            <span class="mono num">${fmtPct(cp.probability * 100)}</span>
          </div>`).join('')}
        <h4 style="margin:14px 0 8px;font-size:12px;text-transform:uppercase;color:var(--text-muted);">Assessment TreeSHAP Drivers</h4>
        ${shap.map((sh) => `
          <div class="shap-bar-row">
            <span>${esc(sh.label)}</span>
            <div class="shap-track"><div class="shap-fill ${sh.shap < 0 ? 'neg' : ''}" style="width:${Math.min(100, (Math.abs(sh.shap) / maxS) * 100).toFixed(1)}%;"></div></div>
            <span class="mono num">${sh.shap >= 0 ? '+' : ''}${sh.shap.toFixed(4)}</span>
          </div>`).join('')}
        <div style="font-size:11.5px;color:var(--text-muted);margin-top:10px;">${esc(pr.disclaimer)}</div>`;
    });

    renderIcons();
  }

  // ------------------------------------------------------------------
  // Router, Theme, Sidebar, Notifications, Global Search
  // ------------------------------------------------------------------
  async function navigate(view) {
    state.view = view;
    window.TrinodeCharts.destroyAll();
    document.querySelectorAll('.nav-item, .nav-subitem').forEach((el) => {
      el.classList.toggle('active', el.dataset.view === view);
    });
    const activeSub = document.querySelector(`.nav-subitem[data-view="${view}"]`);
    if (activeSub) activeSub.closest('.nav-group')?.classList.add('open');

    // Close mobile sidebar if open
    document.getElementById('sidebar')?.classList.remove('mobile-open');
    document.getElementById('mobileBackdrop')?.classList.remove('open');

    showSkeleton();
    try {
      if (view === 'overview') await renderOverview();
      else if (view === 'live-predictor') await renderLivePredictor();
      else if (view.startsWith('feeder-')) await renderFeederModule(view);
      else if (view.startsWith('insp-')) await renderInspectionModule(view);
      else if (view === 'hotspot-feeders') await renderHotspotFeeders();
      else if (view === 'hotspot-areas') await renderHotspotAreas();
      else if (view === 'hotspot-priority' || view.startsWith('rev-')) await renderRevenueSimulator(view);
      else if (view.startsWith('rep-')) await renderReportsModule(view);
      else if (view.startsWith('model-')) await renderModelModule(view);
      else if (view.startsWith('data-')) await renderDataModule(view);
      else if (view === 'settings') renderSettings();
      else await renderOverview();
    } catch (err) {
      document.getElementById('workspace').innerHTML = unavailableBanner('Error Loading View', String(err.message || err));
    }
  }

  function applyTheme(theme) {
    state.settings.theme = theme;
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('trinode_theme', theme);
    const icon = document.getElementById('themeIcon');
    if (icon) icon.setAttribute('data-lucide', theme === 'dark' ? 'sun' : 'moon');
    renderIcons();
  }

  function toggleTheme() {
    applyTheme(state.settings.theme === 'dark' ? 'light' : 'dark');
    navigate(state.view);
  }

  function updateNotifPopover() {
    const dot = document.getElementById('notifDot');
    const list = document.getElementById('notifList');
    if (dot) dot.style.display = state.lastAlerts.length ? 'block' : 'none';
    if (list) {
      list.innerHTML = state.lastAlerts.length ? state.lastAlerts.map((a) => `
        <div class="alert-item ${esc(a.severity)}" style="padding:10px 12px;">
          <div>
            <div style="font-weight:600;font-size:12.5px;">${esc(a.title)}</div>
            <div style="font-size:11.5px;color:var(--text-secondary);margin-top:2px;">${esc(a.detail)}</div>
          </div>
        </div>`).join('') : '<div style="font-size:12.5px;color:var(--text-muted);">No active alerts.</div>';
    }
  }

  async function refreshData() {
    await apiPost('/api/data/refresh');
    state.filters = await apiGet('/api/filters');
    await navigate(state.view);
  }

  async function init() {
    applyTheme(state.settings.theme);
    const dateEl = document.getElementById('currentDateLabel');
    if (dateEl) {
      dateEl.textContent = new Date().toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
    }

    // Sidebar accordion & nav
    document.querySelectorAll('[data-toggle-group]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const sidebar = document.getElementById('sidebar');
        if (sidebar.classList.contains('collapsed')) {
          sidebar.classList.remove('collapsed');
        }
        btn.closest('.nav-group')?.classList.toggle('open');
      });
    });
    document.querySelectorAll('[data-view]').forEach((btn) => {
      btn.addEventListener('click', () => navigate(btn.dataset.view));
    });

    // Collapse / Mobile drawer
    document.getElementById('collapseSidebarBtn')?.addEventListener('click', () => {
      document.getElementById('sidebar').classList.toggle('collapsed');
    });
    document.getElementById('mobileMenuBtn')?.addEventListener('click', () => {
      document.getElementById('sidebar').classList.add('mobile-open');
      document.getElementById('mobileBackdrop').classList.add('open');
    });
    document.getElementById('mobileBackdrop')?.addEventListener('click', () => {
      document.getElementById('sidebar').classList.remove('mobile-open');
      document.getElementById('mobileBackdrop').classList.remove('open');
    });

    // Header actions
    document.getElementById('themeToggleBtn')?.addEventListener('click', toggleTheme);
    document.getElementById('refreshDataBtn')?.addEventListener('click', refreshData);
    document.getElementById('notifBtn')?.addEventListener('click', () => {
      document.getElementById('notifPopover').classList.toggle('open');
    });
    document.getElementById('closeNotifBtn')?.addEventListener('click', () => {
      document.getElementById('notifPopover').classList.remove('open');
    });
    document.getElementById('closeModalBtn')?.addEventListener('click', () => {
      document.getElementById('detailModal').classList.remove('open');
    });
    document.getElementById('detailModal')?.addEventListener('click', (e) => {
      if (e.target.id === 'detailModal') e.target.classList.remove('open');
    });

    // Global search -> jump to Feeder Audit search
    document.getElementById('globalSearchInput')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        const val = e.target.value.trim();
        state.feederQuery.search = val;
        state.feederQuery.page = 1;
        navigate('feeder-audit');
      }
    });

    try {
      state.filters = await apiGet('/api/filters');
    } catch (_) {}

    renderIcons();
    await navigate('overview');
  }

  window.TrinodeApp = { navigate, openFeederModal, refreshData };
  window.addEventListener('DOMContentLoaded', init);
})();
