"""Self-contained, offline-ready HTML dashboard for the Mini Clinical Data Platform."""

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Mini Clinical Data Platform</title>
<style>
  :root {
    --bg: #f4f7fb;
    --card: #ffffff;
    --text: #0f172a;
    --muted: #64748b;
    --border: #e2e8f0;
    --primary: #1d4ed8;
    --primary-soft: #eff6ff;
    --green: #059669;
    --green-soft: #ecfdf5;
    --red: #dc2626;
    --red-soft: #fef2f2;
    --amber: #d97706;
    --amber-soft: #fffbeb;
    --radius: 14px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }
  header {
    background: linear-gradient(120deg, #0f172a 0%, #1e3a8a 100%);
    color: #fff;
    padding: 28px 24px;
  }
  .wrap { max-width: 1120px; margin: 0 auto; }
  .header-row {
    display: flex; flex-wrap: wrap; gap: 16px;
    align-items: center; justify-content: space-between;
  }
  h1 { margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.02em; }
  .subtitle { margin: 6px 0 0; color: #cbd5e1; font-size: 14px; }
  .badges { display: flex; flex-wrap: wrap; gap: 8px; }
  .badge {
    padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600;
    background: rgba(255,255,255,0.14); color: #fff; border: 1px solid rgba(255,255,255,0.22);
  }
  .badge.ok { background: rgba(16,185,129,0.25); border-color: rgba(16,185,129,0.5); }
  main { padding: 24px; }
  .grid { display: grid; gap: 18px; grid-template-columns: repeat(12, 1fr); margin-bottom: 18px; }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 20px;
    box-shadow: 0 2px 10px rgba(15,23,42,0.03);
  }
  .col-4 { grid-column: span 4; }
  .col-5 { grid-column: span 5; }
  .col-6 { grid-column: span 6; }
  .col-7 { grid-column: span 7; }
  .col-8 { grid-column: span 8; }
  .col-12 { grid-column: span 12; }
  @media (max-width: 900px) {
    .col-4, .col-5, .col-6, .col-7, .col-8 { grid-column: span 12; }
  }
  h2 {
    margin: 0 0 12px; font-size: 16px; font-weight: 700;
    display: flex; align-items: center; justify-content: space-between;
  }
  .kpi-num { font-size: 52px; font-weight: 800; color: var(--primary); line-height: 1; margin: 6px 0; }
  .kpi-label { font-size: 13px; color: var(--muted); }
  .question-box {
    background: var(--primary-soft); border-left: 4px solid var(--primary);
    padding: 10px 14px; border-radius: 8px; font-size: 13px; color: #1e3a8a; margin-bottom: 12px;
  }
  .btn {
    border: 0; border-radius: 9px; padding: 9px 15px; font-size: 13px; font-weight: 600;
    cursor: pointer; background: var(--primary); color: #fff; transition: opacity .15s;
  }
  .btn:hover { opacity: 0.9; }
  .btn.secondary { background: #e2e8f0; color: var(--text); }
  .btn.danger { background: var(--red); }
  .btn-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  .funnel-row { margin-bottom: 10px; }
  .funnel-meta { display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 4px; }
  .bar-bg { background: #e2e8f0; border-radius: 999px; height: 11px; overflow: hidden; }
  .bar-fill { background: linear-gradient(90deg, #2563eb, #0ea5e9); height: 100%; border-radius: 999px; transition: width .35s ease; }
  .form-grid { display: grid; gap: 10px; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }
  label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 3px; font-weight: 600; }
  input, select {
    width: 100%; padding: 8px 10px; border: 1px solid var(--border);
    border-radius: 8px; font-size: 13px; background: #fff; color: var(--text);
  }
  .result-box {
    margin-top: 14px; padding: 14px; border-radius: 10px; font-size: 14px;
    border: 1px solid var(--border); background: #f8fafc;
  }
  .result-box.allowed { background: var(--green-soft); border-color: #a7f3d0; color: #065f46; }
  .result-box.blocked { background: var(--red-soft); border-color: #fecaca; color: #991b1b; }
  .alert-pill {
    display: inline-block; margin-top: 6px; padding: 4px 10px; border-radius: 999px;
    font-size: 12px; font-weight: 700; background: var(--amber-soft); color: #92400e;
    border: 1px solid #fcd34d;
  }
  .chip {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
  }
  .chip.pass { background: var(--green-soft); color: var(--green); }
  .chip.block { background: var(--red-soft); color: var(--red); }
  .chip.warn { background: var(--amber-soft); color: var(--amber); }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }
  th { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .table-scroll { max-height: 290px; overflow: auto; }
  .links a { color: #93c5fd; text-decoration: none; font-size: 13px; font-weight: 600; }
  .links a:hover { text-decoration: underline; }
  .footer { text-align: center; padding: 18px; color: var(--muted); font-size: 12px; }
</style>
</head>
<body>
<header>
  <div class="wrap header-row">
    <div>
      <h1>Mini Clinical Data Platform</h1>
      <p class="subtitle">Clean, pseudonymized, aggregate-only clinical research store · Dumroo Hackathon 2026</p>
    </div>
    <div>
      <div class="badges" id="headerBadges">
        <span class="badge ok">k &ge; 10 Enforced</span>
        <span class="badge ok">Zero PII Output</span>
        <span class="badge" id="shiftBadge">Checking store...</span>
      </div>
      <div class="links" style="margin-top:8px; text-align:right;">
        <a href="/docs" target="_blank">OpenAPI / Swagger Docs &rarr;</a>
      </div>
    </div>
  </div>
</header>

<main class="wrap">
  <!-- Row 1: Research Question Answer + Cohort Funnel -->
  <div class="grid">
    <section class="card col-5">
      <h2>
        <span>Research Question Answer</span>
        <span class="chip pass" id="rqStatus">LIVE</span>
      </h2>
      <div class="question-box">
        Patients aged <strong>&ge; 18</strong> when starting <strong>metformin</strong>, with type 2 diabetes
        (SNOMED <code>44054006</code>), and <strong>&ge; 1 HbA1c</strong> (LOINC <code>4548-4</code>)
        <strong>&gt; 5.7%</strong> on a strictly later calendar day.
      </div>
      <div class="kpi-num" id="rqCount">—</div>
      <div class="kpi-label" id="rqSub">Loading from clean SQLite store...</div>
      <div class="btn-row">
        <button class="btn" onclick="loadRQ(true)">All Metformin (incl. combos)</button>
        <button class="btn secondary" onclick="loadRQ(false)">Plain Metformin Only</button>
      </div>
      <div id="rqAlert"></div>
    </section>

    <section class="card col-7">
      <h2>
        <span>Privacy-Safe Cohort Funnel</span>
        <span style="font-size:12px;color:var(--muted);font-weight:500;">k &ge; 10 per step</span>
      </h2>
      <div id="funnel">Loading funnel...</div>
    </section>
  </div>

  <!-- Row 2: Interactive Aggregate Query Explorer -->
  <div class="grid">
    <section class="card col-12">
      <h2>
        <span>Aggregate Query Explorer (No Individual Records Ever Returned)</span>
        <span class="chip pass">Parameterized SQL</span>
      </h2>
      <form id="queryForm" onsubmit="runCustomQuery(event)">
        <div class="form-grid">
          <div>
            <label for="fDiag">Diagnosis (SNOMED)</label>
            <input id="fDiag" placeholder="e.g. 44054006" />
          </div>
          <div>
            <label for="fDrug">Drug (generic / brand)</label>
            <input id="fDrug" placeholder="e.g. metformin" />
          </div>
          <div>
            <label for="fLab">Lab (LOINC)</label>
            <input id="fLab" placeholder="e.g. 4548-4" />
          </div>
          <div>
            <label for="fOp">Lab Operator</label>
            <select id="fOp">
              <option value="">(any)</option>
              <option value=">">&gt;</option>
              <option value=">=">&ge;</option>
              <option value="<">&lt;</option>
              <option value="<=">&le;</option>
              <option value="=">=</option>
            </select>
          </div>
          <div>
            <label for="fVal">Lab Value</label>
            <input id="fVal" type="number" step="0.1" placeholder="e.g. 5.7" />
          </div>
          <div>
            <label for="fGender">Gender</label>
            <select id="fGender">
              <option value="">All</option>
              <option value="M">M</option>
              <option value="F">F</option>
            </select>
          </div>
        </div>
        <div class="btn-row">
          <button class="btn" type="submit">Run Safe Aggregate Query</button>
          <button class="btn secondary" type="button" onclick="preset('44054006','metformin','4548-4','>','5.7','')">Preset: T2D + Metformin + HbA1c &gt; 5.7%</button>
          <button class="btn danger" type="button" onclick="preset('427089005','','','','','')">Test k&lt;10 Block (Rare Cohort)</button>
          <button class="btn secondary" type="button" onclick="preset('\' OR \'1\'=\'1','','','','','')">Test SQL Injection Safety</button>
        </div>
      </form>
      <div id="queryResult" class="result-box">Run a query above to test aggregate counting, <code>k &lt; 10</code> HTTP 403 suppression, and differencing alerts.</div>
    </section>
  </div>

  <!-- Row 3: Ingestion / Rejection Summary + Audit Log -->
  <div class="grid">
    <section class="card col-6">
      <h2><span>Ingestion &amp; Rejections Audit</span></h2>
      <div class="table-scroll">
        <table>
          <thead><tr><th>File</th><th class="num">Input</th><th class="num">Clean</th><th class="num">Removed</th></tr></thead>
          <tbody id="ingestBody"></tbody>
        </table>
      </div>
      <h2 style="margin-top:16px;"><span>Rejections by Reason</span></h2>
      <div class="table-scroll">
        <table>
          <thead><tr><th>File</th><th>Reason Code</th><th class="num">Rows</th></tr></thead>
          <tbody id="rejBody"></tbody>
        </table>
      </div>
    </section>

    <section class="card col-6">
      <h2><span>Normalization Rules Applied</span></h2>
      <div class="table-scroll">
        <table>
          <thead><tr><th>File</th><th>Rule</th><th class="num">Affected</th></tr></thead>
          <tbody id="normBody"></tbody>
        </table>
      </div>
      <h2 style="margin-top:16px;">
        <span>Privacy Query Audit Ledger</span>
        <button class="btn secondary" style="padding:4px 10px;font-size:11px;" onclick="loadAudit()">Refresh</button>
      </h2>
      <div class="table-scroll">
        <table>
          <thead><tr><th>Endpoint</th><th>Bucket</th><th>Status</th><th>Differencing</th></tr></thead>
          <tbody id="auditBody"></tbody>
        </table>
      </div>
    </section>
  </div>
</main>

<div class="footer">
  Synthetic data only (Coherent Data Set, MITRE, CC BY 4.0) · Built with FastAPI + SQLite · No individual patient records exposed
</div>

<script>
const fmt = (n) => (n === null || n === undefined) ? '—' : Number(n).toLocaleString();

async function loadSummary() {
  const res = await fetch('/summary');
  if (!res.ok) return;
  const s = await res.json();
  const badge = document.getElementById('shiftBadge');
  badge.textContent = s.date_shifting_enabled ? 'Date Shifting: ON' : 'Date Shifting: OFF';
  if (s.date_shifting_enabled) badge.classList.add('ok');

  const files = ['patients.csv', 'conditions.csv', 'medications.csv', 'observations.csv'];
  document.getElementById('ingestBody').innerHTML = files.map(f => {
    const inp = (s.input_rows || {})[f] || 0;
    const cln = (s.clean_rows || {})[f] || 0;
    return `<tr><td><code>${f}</code></td><td class="num">${fmt(inp)}</td><td class="num">${fmt(cln)}</td><td class="num">${fmt(inp - cln)}</td></tr>`;
  }).join('');

  const rejs = s.rejections_by_reason || [];
  document.getElementById('rejBody').innerHTML = rejs.length
    ? rejs.map(r => `<tr><td><code>${r.source_file}</code></td><td><code>${r.reason_code}</code></td><td class="num">${fmt(r.count)}</td></tr>`).join('')
    : '<tr><td colspan="3" style="color:var(--muted);">No rejections recorded.</td></tr>';

  document.getElementById('normBody').innerHTML = (s.normalization_rules || [])
    .map(n => `<tr><td><code>${n.source_file}</code></td><td title="${n.description}"><code>${n.rule_name}</code></td><td class="num">${fmt(n.affected_rows)}</td></tr>`)
    .join('');
}

async function loadRQ(includeCombos) {
  const res = await fetch(`/research-question?include_combos=${includeCombos}`);
  const data = await res.json();
  const countEl = document.getElementById('rqCount');
  const subEl = document.getElementById('rqSub');
  const statusEl = document.getElementById('rqStatus');
  const alertEl = document.getElementById('rqAlert');

  if (data.suppressed) {
    countEl.textContent = 'SUPPRESSED';
    countEl.style.fontSize = '30px';
    countEl.style.color = 'var(--red)';
    subEl.textContent = data.reason;
    statusEl.className = 'chip block';
    statusEl.textContent = 'HTTP 403';
  } else {
    countEl.textContent = fmt(data.count);
    countEl.style.fontSize = '52px';
    countEl.style.color = 'var(--primary)';
    subEl.textContent = includeCombos ? 'Qualifying patients (all metformin rows incl. combos)' : 'Qualifying patients (plain metformin only)';
    statusEl.className = 'chip pass';
    statusEl.textContent = 'HTTP 200';
  }
  alertEl.innerHTML = data.differencing_alert
    ? `<div class="alert-pill">&#9888; ${data.differencing_warning}</div>`
    : '';
  loadAudit();
}

async function loadFunnel() {
  const res = await fetch('/research-question/funnel');
  const data = await res.json();
  const steps = data.steps || [];
  const maxVal = Math.max(1, ...steps.map(s => s.suppressed ? 0 : (s.count || 0)));
  document.getElementById('funnel').innerHTML = steps.map(s => {
    const pct = s.suppressed ? 0 : Math.max(2, (s.count / maxVal) * 100);
    const val = s.suppressed ? '<span class="chip block">SUPPRESSED (&lt;10)</span>' : `<strong>${fmt(s.count)}</strong>`;
    return `<div class="funnel-row">
      <div class="funnel-meta"><span>${s.label}</span><span>${val}</span></div>
      <div class="bar-bg"><div class="bar-fill" style="width:${pct}%"></div></div>
    </div>`;
  }).join('');
}

function preset(diag, drug, lab, op, val, gender) {
  document.getElementById('fDiag').value = diag;
  document.getElementById('fDrug').value = drug;
  document.getElementById('fLab').value = lab;
  document.getElementById('fOp').value = op;
  document.getElementById('fVal').value = val;
  document.getElementById('fGender').value = gender;
  document.getElementById('queryForm').requestSubmit();
}

async function runCustomQuery(e) {
  e.preventDefault();
  const params = new URLSearchParams();
  const diag = document.getElementById('fDiag').value.trim();
  const drug = document.getElementById('fDrug').value.trim();
  const lab = document.getElementById('fLab').value.trim();
  const op = document.getElementById('fOp').value;
  const val = document.getElementById('fVal').value;
  const gender = document.getElementById('fGender').value;
  if (diag) params.set('diagnosis_code', diag);
  if (drug) params.set('drug_name', drug);
  if (lab) params.set('lab_code', lab);
  if (op) params.set('lab_op', op);
  if (val !== '') params.set('lab_value', val);
  if (gender) params.set('gender', gender);

  const box = document.getElementById('queryResult');
  const res = await fetch('/query/count?' + params.toString());
  const data = await res.json();

  if (res.status === 403 || data.suppressed) {
    box.className = 'result-box blocked';
    box.innerHTML = `<strong>HTTP ${res.status} — BLOCKED (Privacy Protection)</strong><br>${data.reason || 'Suppressed'}` +
      (data.differencing_alert ? `<br><span class="alert-pill">&#9888; ${data.differencing_warning}</span>` : '');
  } else if (!res.ok) {
    box.className = 'result-box blocked';
    box.innerHTML = `<strong>HTTP ${res.status} — Rejected</strong><br>${data.detail || 'Invalid query'}`;
  } else {
    box.className = 'result-box allowed';
    box.innerHTML = `<strong>HTTP 200 — ${fmt(data.count)} matching patients</strong> (k &ge; ${data.min_cell_size} satisfied; no individual rows returned)` +
      (data.differencing_alert ? `<br><span class="alert-pill">&#9888; ${data.differencing_warning}</span>` : '');
  }
  loadAudit();
}

async function loadAudit() {
  const res = await fetch('/audit/queries?limit=12');
  if (!res.ok) return;
  const data = await res.json();
  const rows = data.entries || [];
  document.getElementById('auditBody').innerHTML = rows.length
    ? rows.map(r => `<tr>
        <td><code>${r.endpoint}</code></td>
        <td><code>${r.cohort_size_bucket}</code></td>
        <td>${r.suppressed ? '<span class="chip block">BLOCKED</span>' : '<span class="chip pass">ALLOWED</span>'}</td>
        <td>${r.differencing_alert ? '<span class="chip warn">ALERT</span>' : '<span style="color:var(--muted);">—</span>'}</td>
      </tr>`).join('')
    : '<tr><td colspan="4" style="color:var(--muted);">No queries logged yet.</td></tr>';
}

(async () => {
  await Promise.all([loadSummary(), loadFunnel(), loadRQ(true)]);
})();
</script>
</body>
</html>
"""
