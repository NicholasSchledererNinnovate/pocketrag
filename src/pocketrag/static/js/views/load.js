// Load and queue tab: simulated users, the model queue in front of Ollama, and the latency each user feels.
(() => {
  const root = document.querySelector('[data-view="load"]');
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const sec = ms => ms == null ? '–' : (ms / 1000).toFixed(1) + ' s';
  // phases, categorical slots in fixed order (validated palette)
  const ARRIVAL = {burst: 'All at once', steady: 'One by one'};
  const PH = [['retrieve', 'Retrieval', 'k1'], ['queue', 'Waiting in the queue', 'k2'], ['read', 'Model reads the prompt', 'k3'], ['write', 'Model writes the answer', 'k4']];
  const cfg = Object.assign({users: 6, per_user: 2, arrival: 'burst', spacing_ms: 1500, think_ms: 1000, max_tokens: 120}, JSON.parse(localStorage.getItem('aa.sim') || '{}'));
  let run = null, qs = {slots: 2, max_waiting: 24, active: 0, waiting: 0}, qhist = [], past = JSON.parse(localStorage.getItem('aa.simruns') || '[]'), tip;

  root.innerHTML = `
    <h1>Load and queue</h1>
    <p class="lede">One GPU can only write a few answers at the same time. When more people ask at once, someone waits.
      Here simulated users send real questions through the real pipeline. A queue in the API decides who goes next:
      it lets at most <i>slots</i> requests use the model at once, and turns people away when too many are waiting.</p>
    <div class="cols loadcols">
      <div class="ctl card">
        <h2 style="margin:0">Users</h2>
        <label>Simulated users <b id="lUsersV"></b><input type="range" min="1" max="20" id="lUsers"></label>
        <label>Questions per user <b id="lPerV"></b><input type="range" min="1" max="5" id="lPer"></label>
        <label>Arrival<span class="seg-ctl"><button type="button" data-arr="burst">All at once</button><button type="button" data-arr="steady">One by one</button></span></label>
        <label id="lSpWrap">Gap between arrivals <b id="lSpV"></b><input type="range" min="250" max="6000" step="250" id="lSp"></label>
        <label>Answer length cap <b id="lTokV"></b><input type="range" min="32" max="400" step="8" id="lTok"></label>
        <h2 style="margin:8px 0 0">Queue (applies immediately)</h2>
        <label>Model slots <b id="lSlotsV"></b><input type="range" min="1" max="8" id="lSlots"></label>
        <label>Max waiting before turning people away <b id="lMaxV"></b><input type="range" min="0" max="40" id="lMax"></label>
        <div class="row-f"><button class="btn primary" type="button" id="lGo">Start</button><button class="btn" type="button" id="lStop" disabled>Stop</button></div>
        <p class="note">Ollama has its own limit on parallel requests. Past it, extra slots just move the waiting from our queue into Ollama, where you can't see it: watch "Model reads the prompt" grow.</p>
      </div>
      <div>
        <div class="card"><div class="stats" id="lStats"></div>
          <div class="row-f" style="margin-top:12px;gap:24px">
            <div><span class="note">Model slots in use</span><div class="gauge" id="lGauge"></div></div>
            <div style="flex:1;min-width:240px" class="chart"><span class="note">Queue over time</span><div id="lQChart"></div></div>
          </div></div>
        <h2 style="margin-top:22px">Each user's requests</h2>
        <div class="card"><ul class="klegend" id="lLegend" style="margin-bottom:10px"></ul><div class="lanesim" id="lLanes"><p class="note">Press Start.</p></div><div class="axis" id="lAxis"></div></div>
        <h2 style="margin-top:22px">Runs to compare</h2>
        <div class="card" id="lPast"></div>
      </div>
    </div>`;
  const $ = id => root.querySelector('#' + id);
  $('lLegend').innerHTML = PH.map(([, l, c]) => `<li><span class="kdot ${c}"></span>${l}</li>`).join('') + '<li><span class="kdot" style="background:#b0443c"></span>Turned away</li>';

  const bindRange = (id, key, fmt, apply) => {
    const el = $(id); el.value = key in cfg ? cfg[key] : qs[key];
    const show = () => { $(id + 'V').textContent = fmt(+el.value); };
    el.addEventListener('input', () => { show(); if (apply) return; cfg[key] = +el.value; localStorage.setItem('aa.sim', JSON.stringify(cfg)); });
    if (apply) el.addEventListener('change', () => apply(+el.value));
    show();
  };
  bindRange('lUsers', 'users', v => v); bindRange('lPer', 'per_user', v => v);
  bindRange('lSp', 'spacing_ms', v => sec(v)); bindRange('lTok', 'max_tokens', v => v + ' tokens');
  const setQueue = body => fetch('/queue', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(body)}).then(r => r.json()).then(s => { qs = s; paint(); });
  function syncArr(){ root.querySelectorAll('[data-arr]').forEach(b => b.setAttribute('aria-pressed', b.dataset.arr === cfg.arrival)); $('lSpWrap').hidden = cfg.arrival !== 'steady'; }
  root.addEventListener('click', e => { const b = e.target.closest('[data-arr]'); if (b){ cfg.arrival = b.dataset.arr; localStorage.setItem('aa.sim', JSON.stringify(cfg)); syncArr(); } });
  syncArr();

  async function loadQueue(){
    qs = await fetch('/queue').then(r => r.json());
    $('lSlots').value = qs.slots; $('lMax').value = qs.max_waiting;
    bindRange('lSlots', 'slots', v => v, v => setQueue({slots: v}));
    bindRange('lMax', 'max_waiting', v => v, v => setQueue({max_waiting: v}));
    paint();
  }

  $('lGo').addEventListener('click', async () => {
    const r = await fetch('/sim/start', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({...cfg, collection: 'fastapi-docs'})});
    const j = await r.json(); if (!r.ok){ alert(j.detail || 'Could not start'); }
  });
  $('lStop').addEventListener('click', () => fetch('/sim/stop', {method: 'POST'}));

  // ---- metrics -------------------------------------------------------------------------
  const pct = (a, p) => { if (!a.length) return null; const s = [...a].sort((x, y) => x - y); return s[Math.min(s.length - 1, Math.floor(p * s.length))]; };
  function metrics(){
    const reqs = run ? [...run.reqs.values()] : [];
    const done = reqs.filter(r => r.done != null);
    const lat = done.map(r => r.done - r.arrive), wait = done.filter(r => r.admitted != null).map(r => r.admitted - (r.queued ?? r.admitted));
    const ttft = done.filter(r => r.first != null).map(r => r.first - r.arrive);
    const toks = done.reduce((a, r) => a + (r.tokens || 0), 0);
    const span = run ? ((run.end ?? Date.now()) - run.start) / 1000 : 0;
    return {n: reqs.length, done: done.length, rejected: reqs.filter(r => r.rejected != null).length, errors: reqs.filter(r => r.error).length,
      p50: pct(lat, .5), p95: pct(lat, .95), ttft50: pct(ttft, .5), wait50: pct(wait, .5), wait95: pct(wait, .95), tps: span ? toks / span : 0, span};
  }

  function paint(){
    const m = metrics();
    $('lStats').innerHTML = [[`${m.done}/${m.n}`, 'answered'], [m.rejected, 'turned away'], [sec(m.p50), 'typical wait for a full answer (p50)'], [sec(m.p95), 'slowest 1 in 20 (p95)'],
      [sec(m.ttft50), 'typical time to first word'], [sec(m.wait50), 'typical time in the queue'], [m.tps ? m.tps.toFixed(1) : '–', 'tokens per second, all users']]
      .map(([v, l]) => `<div class="stat"><b>${v}</b><span>${l}</span></div>`).join('');
    $('lGauge').innerHTML = Array.from({length: qs.slots}, (_, i) => `<i class="${i < qs.active ? 'busy' : ''}" title="slot ${i + 1}${i < qs.active ? ': generating' : ': free'}"></i>`).join('') +
      '<span class="note" style="margin:0 6px">+</span>' + Array.from({length: Math.min(qs.waiting, 30)}, () => '<i class="wait" title="waiting"></i>').join('') +
      `<span class="note mono" style="margin-left:6px">${qs.active}/${qs.slots} busy · ${qs.waiting} waiting</span>`;
    paintQChart(); paintLanes();
  }

  function paintQChart(){
    if (!run || qhist.length < 2){ $('lQChart').innerHTML = '<p class="note">Starts with a run.</p>'; return; }
    const W = 520, H = 90, L = 26, B = 16, T = 6, end = run.end ?? Date.now(), span = Math.max(1000, end - run.start);
    const ymax = Math.max(2, ...qhist.map(h => h.waiting + h.active));
    const x = t => L + (t - run.start) / span * (W - L - 6), y = v => H - B - v / ymax * (H - B - T);
    const step = key => { let d = ''; qhist.forEach((h, i) => { const v = key(h); d += i ? `H${x(h.t)}V${y(v)}` : `M${x(h.t)},${y(v)}`; }); return d + `H${x(end)}`; };
    $('lQChart').innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Requests waiting and generating over time">
      <line class="ax" x1="${L}" x2="${W - 6}" y1="${y(0)}" y2="${y(0)}"/><text x="${L - 4}" y="${y(ymax) + 4}" text-anchor="end">${ymax}</text><text x="${L - 4}" y="${y(0) + 3}" text-anchor="end">0</text>
      <path d="${step(h => h.active)}" fill="none" stroke="#257de0" stroke-width="2"/><path d="${step(h => h.waiting)}" fill="none" stroke="#f47230" stroke-width="2"/>
      <text x="${W - 6}" y="${H - 3}" text-anchor="end">${sec(span)}</text></svg>
      <ul class="klegend"><li><span class="kdot k1"></span>generating</li><li><span class="kdot k2"></span>waiting</li></ul>`;
  }

  function paintLanes(){
    if (!run){ return; }
    const now = run.end ?? Date.now(), span = Math.max(4000, now - run.start);
    const X = t => ((t - run.start) / span * 100).toFixed(2) + '%', Wd = (a, b) => Math.max(.3, (b - a) / span * 100).toFixed(2) + '%';
    const users = new Map();
    for (const r of run.reqs.values()){ if (!users.has(r.user)) users.set(r.user, []); users.get(r.user).push(r); }
    $('lLanes').innerHTML = [...users.keys()].sort((a, b) => a - b).map(u => `<div class="lane"><span>user ${u}</span><div class="track">${users.get(u).map(r => {
      const end = r.done ?? r.error ?? now, segs = [];
      const add = (a, b, k, label) => { if (a == null) return; const bb = b ?? end; segs.push(`<i class="${k}" style="left:${X(a)};width:${Wd(a, bb)}" data-tip="${esc(label)}: ${sec(bb - a)} · ${esc(r.q)}"></i>`); };
      add(r.arrive, r.retrieved, 'k1', 'Retrieval'); add(r.queued, r.admitted, 'k2', 'Waiting in the queue');
      add(r.admitted, r.first, 'k3', 'Model reads the prompt'); add(r.first, r.done, 'k4', 'Model writes the answer');
      if (r.rejected != null) segs.push(`<b style="left:${X(r.rejected)}" data-tip="Turned away: the queue was full"></b>`);
      return segs.join('');
    }).join('')}</div></div>`).join('');
    $('lAxis').innerHTML = [0, .25, .5, .75, 1].map(f => `<span>${sec(span * f)}</span>`).join('');
  }

  function paintPast(){
    $('lPast').innerHTML = past.length ? `<div style="overflow-x:auto"><table class="t"><thead><tr><th>Users</th><th>Arrival</th><th class="num">Slots</th><th class="num">Answered</th><th class="num">Turned away</th>
      <th class="num">p50</th><th class="num">p95</th><th class="num">Queue p50</th><th class="num">Tokens/s</th></tr></thead><tbody>${past.map(p => `<tr><td>${p.users}×${p.per_user}</td><td>${ARRIVAL[p.arrival] || esc(p.arrival)}</td>
      <td class="num">${p.slots}</td><td class="num">${p.done}</td><td class="num">${p.rejected}</td><td class="num">${sec(p.p50)}</td><td class="num">${sec(p.p95)}</td><td class="num">${sec(p.wait50)}</td><td class="num">${p.tps.toFixed(1)}</td></tr>`).join('')}</tbody></table></div>
      <p class="note">Try the same users with 1, 2 and 4 slots. More slots cut the queue, but each answer gets slower once the GPU is shared.</p>
      <button class="btn" type="button" id="lClear">Clear</button>` : '<p class="note">Finished runs land here, so you can compare settings.</p>';
    $('lClear')?.addEventListener('click', () => { past = []; localStorage.removeItem('aa.simruns'); paintPast(); });
  }

  let raf = null;
  const soon = () => { if (!raf) raf = requestAnimationFrame(() => { raf = null; paint(); }); };
  setInterval(() => { if (run && !run.end) soon(); }, 250);

  AA.on(ev => {
    if (ev.node === 'queue' && ev.state === 'state'){ qs = ev; if (run && !run.end) qhist.push({t: ev.t, active: ev.active, waiting: ev.waiting}); soon(); return; }
    if (ev.node !== 'sim') return;
    if (ev.state === 'start'){ run = {id: ev.rid, start: ev.t, reqs: new Map(), cfg: ev}; qhist = [{t: ev.t, active: qs.active, waiting: qs.waiting}]; $('lGo').disabled = true; $('lStop').disabled = false; soon(); return; }
    if (!run) return;
    if (ev.state === 'finish'){
      run.end = ev.t; $('lGo').disabled = false; $('lStop').disabled = true;
      const m = metrics();
      past.unshift({users: run.cfg.users, per_user: run.cfg.per_user, arrival: run.cfg.arrival, slots: qs.slots, ...m}); past = past.slice(0, 12);
      localStorage.setItem('aa.simruns', JSON.stringify(past)); paintPast(); soon(); return;
    }
    let r = run.reqs.get(ev.rid);
    if (!r){ r = {user: ev.user, q: ev.question || ''}; run.reqs.set(ev.rid, r); }
    const map = {arrive: 'arrive', retrieved: 'retrieved', queued: 'queued', admitted: 'admitted', first_token: 'first', done: 'done', rejected: 'rejected', error: 'error'};
    if (map[ev.state]) r[map[ev.state]] = ev.t;
    if (ev.state === 'rejected'){ r.done = null; }
    if (ev.state === 'done') r.tokens = ev.tokens;
    if (ev.question) r.q = ev.question;
    soon();
  });

  root.addEventListener('mouseover', e => {
    const el = e.target.closest('[data-tip]');
    if (!tip){ tip = document.createElement('div'); tip.className = 'tip'; document.body.appendChild(tip); }
    if (!el){ tip.classList.remove('on'); return; }
    tip.textContent = el.dataset.tip; const r = el.getBoundingClientRect();
    tip.style.left = Math.min(innerWidth - 290, r.left) + 'px'; tip.style.top = (r.bottom + 6) + 'px'; tip.classList.add('on');
  });
  root.addEventListener('mouseleave', () => tip?.classList.remove('on'));

  let loaded = false;
  AA.on(ev => { if (ev.node === 'ui' && ev.state === 'view' && ev.view === 'load' && !loaded){ loaded = true; loadQueue(); paintPast(); fetch('/sim').then(r => r.json()).then(s => { if (s.running){ $('lGo').disabled = true; $('lStop').disabled = false; } }); } });
})();
