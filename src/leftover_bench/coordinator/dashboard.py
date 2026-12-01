"""Self-contained live web dashboard (no build step, no external assets)."""

DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>leftover-bench · live dashboard</title>
<style>
  :root { --bg:#0b0f17; --panel:#121826; --line:#1f2937; --text:#e5e7eb; --muted:#94a3b8; --accent:#7c3aed; --good:#22c55e; --warn:#f59e0b; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: radial-gradient(1200px 600px at 10% -10%, #1e1b4b 0%, var(--bg) 55%); color: var(--text); }
  header { padding: 28px 32px 8px; display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; }
  h1 { margin:0; font-size: 22px; letter-spacing:.2px; }
  h1 span { color: var(--accent); }
  .sub { color: var(--muted); font-size: 14px; margin-top: 4px; }
  nav a { color: var(--text); text-decoration:none; border:1px solid var(--line); padding:8px 12px; border-radius:10px; margin-left:8px; font-size:13px; background: var(--panel); }
  nav a:hover { border-color: var(--accent); }
  main { padding: 16px 32px 40px; display:grid; gap:16px; }
  .cards { display:grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
  .card { background: var(--panel); border:1px solid var(--line); border-radius: 14px; padding: 16px; }
  .card .k { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .08em; }
  .card .v { font-size: 26px; font-weight: 700; margin-top: 6px; font-variant-numeric: tabular-nums; }
  .grid2 { display:grid; grid-template-columns: 2fr 1fr; gap:16px; }
  @media (max-width: 900px) { .grid2 { grid-template-columns: 1fr; } }
  table { width:100%; border-collapse: collapse; font-size: 14px; }
  th, td { text-align:left; padding: 10px 8px; border-bottom: 1px solid var(--line); font-variant-numeric: tabular-nums; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing:.06em; }
  .bar { height: 8px; background: #1f2937; border-radius: 99px; overflow:hidden; min-width: 80px; }
  .bar > i { display:block; height:100%; background: linear-gradient(90deg, var(--accent), #22d3ee); }
  .pill { font-size: 11px; padding: 2px 8px; border-radius: 99px; background:#1f2937; color: var(--muted); }
  .live { display:inline-flex; align-items:center; gap:6px; font-size:12px; color: var(--muted); }
  .dot { width:8px; height:8px; border-radius:50%; background: var(--good); box-shadow: 0 0 10px var(--good); }
  .empty { color: var(--muted); padding: 18px 8px; }
  h2 { font-size: 15px; margin: 0 0 10px; }
  code { background:#0f172a; padding:2px 6px; border-radius:6px; }
</style>
</head>
<body>
<header>
  <div>
    <h1>leftover<span>-bench</span></h1>
    <div class="sub">Leftover AI tokens &rarr; open frontier benchmarks &rarr; verified payouts.</div>
  </div>
  <div>
    <span class="live"><span class="dot" id="dot"></span><span id="updated">connecting…</span></span>
    <nav style="display:inline">
      <a href="/docs">API docs</a>
      <a href="/api/v1/leaderboard">JSON</a>
      <a href="https://github.com/Bhanubathini2002/leftover-bench" target="_blank" rel="noopener">GitHub</a>
    </nav>
  </div>
</header>
<main>
  <section class="cards">
    <div class="card"><div class="k">Tokens contributed</div><div class="v" id="tokens">–</div></div>
    <div class="card"><div class="k">Verified tasks</div><div class="v" id="verified">–</div></div>
    <div class="card"><div class="k">Contributors (24h active)</div><div class="v" id="contrib">–</div></div>
    <div class="card"><div class="k">Models benchmarked</div><div class="v" id="models">–</div></div>
    <div class="card"><div class="k">Earned pool (USD)</div><div class="v" id="earned">–</div></div>
    <div class="card"><div class="k">Paid out (USD)</div><div class="v" id="settled">–</div></div>
    <div class="card"><div class="k">Canary pass rate</div><div class="v" id="canary">–</div></div>
  </section>
  <section class="grid2">
    <div class="card">
      <h2>Model leaderboard</h2>
      <table><thead><tr><th>#</th><th>Model</th><th>Score</th><th>Pass rate</th><th>Tasks</th><th>Tokens</th><th>Latency</th></tr></thead>
      <tbody id="lb"><tr><td colspan="7" class="empty">No results yet. Run <code>leftover-bench run</code> to contribute.</td></tr></tbody></table>
    </div>
    <div class="card">
      <h2>Benchmark pass rates</h2>
      <table><thead><tr><th>Suite</th><th>Subs</th><th>Pass</th></tr></thead>
      <tbody id="suites"><tr><td colspan="3" class="empty">Waiting for submissions…</td></tr></tbody></table>
      <h2 style="margin-top:18px">Payout pool</h2>
      <table><tbody id="pool"></tbody></table>
    </div>
  </section>
</main>
<script>
const fmt = n => (n ?? 0).toLocaleString();
const usd = n => '$' + (n ?? 0).toFixed(4);
const pct = n => n == null ? '–' : (n * 100).toFixed(1) + '%';
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const bar = r => `<div class="bar"><i style="width:${Math.round((r||0)*100)}%"></i></div>`;
async function refresh() {
  try {
    const [s, l] = await Promise.all([fetch('/api/v1/stats').then(r => r.json()), fetch('/api/v1/leaderboard').then(r => r.json())]);
    document.getElementById('tokens').textContent = fmt(s.tokens_contributed);
    document.getElementById('verified').textContent = fmt(s.verified_tasks);
    document.getElementById('contrib').textContent = `${fmt(s.contributors)} (${fmt(s.active_contributors_24h)})`;
    document.getElementById('models').textContent = fmt(s.models);
    document.getElementById('earned').textContent = usd(s.payout_pool.earned_usd);
    document.getElementById('settled').textContent = usd(s.payout_pool.settled_usd);
    document.getElementById('canary').textContent = pct(s.canary_pass_rate);
    if (l.models.length) {
      document.getElementById('lb').innerHTML = l.models.map(m => `<tr><td>${m.rank}</td><td><b>${esc(m.model)}</b> <span class="pill">${esc(m.provider)}</span></td><td>${(m.score*100).toFixed(1)}</td><td>${bar(m.pass_rate)} ${pct(m.pass_rate)}</td><td>${fmt(m.tasks)}</td><td>${fmt(m.tokens)}</td><td>${m.avg_latency_ms == null ? '–' : Math.round(m.avg_latency_ms) + ' ms'}</td></tr>`).join('');
    }
    if (s.suites.length) {
      document.getElementById('suites').innerHTML = s.suites.map(x => `<tr><td>${esc(x.suite)}</td><td>${fmt(x.submissions)}</td><td>${bar(x.pass_rate)} ${pct(x.pass_rate)}</td></tr>`).join('');
    }
    const p = s.payout_pool;
    document.getElementById('pool').innerHTML = [['Earned', p.earned_usd], ['Canary penalties', p.penalties_usd], ['Requested', p.requested_usd], ['Settled', p.settled_usd], ['Pending', p.pending_usd], ['Outstanding', p.outstanding_usd]].map(([k, v]) => `<tr><td>${k}</td><td>${usd(v)}</td></tr>`).join('');
    document.getElementById('updated').textContent = 'live · v' + s.version + ' · ' + new Date().toLocaleTimeString();
    document.getElementById('dot').style.background = '';
  } catch (e) {
    document.getElementById('updated').textContent = 'offline – retrying';
    document.getElementById('dot').style.background = '#ef4444';
  }
}
refresh(); setInterval(refresh, 5000);
</script>
</body>
</html>
"""
