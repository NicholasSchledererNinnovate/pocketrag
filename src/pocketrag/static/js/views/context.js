// Context window tab: what fills the model's window, turn by turn, and what gets cut when it's full.
(() => {
  const root = document.querySelector('[data-view="context"]');
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const n = x => (x ?? 0).toLocaleString();
  // categorical slots in fixed order (validated palette): instructions, earlier turns, passages, question, answer room
  const KINDS = [['system', 'Instructions', 'k1'], ['history', 'Earlier turns', 'k2'], ['passage', 'Passages', 'k3'], ['question', 'Your question', 'k4'], ['reserve', 'Room for the answer', 'k5']];
  const K = Object.fromEntries(KINDS.map(([k, l, c]) => [k, {label: l, cls: c}]));
  const CELL = 32; // tokens per square
  const turns = []; const byRid = new Map();
  let tip;

  root.innerHTML = `
    <h1>Context window</h1>
    <p class="lede">A model can only read a fixed number of tokens at once: its context window. Everything it knows about your
      question has to fit inside, together with room for the answer. Turn on memory and ask follow-up questions: each turn adds
      the earlier ones to the prompt, until something has to be cut. Each square below is ${CELL} tokens.</p>
    <div class="cols ctxcols">
      <div>
        <div class="card">
          <div class="row-f" style="justify-content:space-between"><h3 id="cTitle">No question yet</h3><span class="note mono" id="cSum"></span></div>
          <div class="grid-tok" id="cGrid" role="img" aria-label="Context window, one square per ${CELL} tokens"></div>
          <ul class="klegend" id="cLegend"></ul>
          <div id="cCut"></div>
          <details style="margin-top:10px"><summary class="note">Table view</summary><div id="cTable"></div></details>
        </div>
        <h2 style="margin-top:24px">Conversation so far</h2>
        <div class="card"><ul class="turns" id="cTurns"><li class="note">Each question you ask adds a row: how full the window was, by part. The black tick is Ollama's real count.</li></ul></div>
        <h2 style="margin-top:24px">Bigger prompt, slower start</h2>
        <div class="card chart"><div id="cChart"></div>
          <p class="note">Before writing a single word the model has to read the whole prompt, so time to the first token grows with prompt size.</p></div>
      </div>
      <div class="ctl">
        <div class="card ctl">
          <h2 style="margin:0">Ask here</h2>
          <div class="convo" id="cConvo"><p class="note">The answers also appear in the Pipeline chat.</p></div>
          <form class="row-f" id="cAsk"><input type="text" id="cQ" placeholder="Ask, then ask a follow-up" style="flex:1" maxlength="2000"><button class="btn primary" type="submit">Ask</button></form>
          <div class="row-f"><label class="row-f note"><input type="checkbox" id="cMem"> Remember the conversation</label><button class="btn" type="button" id="cNew">New conversation</button></div>
        </div>
        <div class="card ctl">
          <h2 style="margin:0">Settings</h2>
          <label>Context window<span class="seg-ctl" id="cWin">${[1024, 2048, 4096, 8192].map(w => `<button type="button" data-w="${w}">${w / 1024}k</button>`).join('')}</span></label>
          <label>Room kept for the answer<span class="seg-ctl" id="cRes">${[256, 512, 1024].map(w => `<button type="button" data-r="${w}">${w}</button>`).join('')}</span></label>
          <label>When it doesn't fit, cut<span class="seg-ctl" id="cStrat">
            <button type="button" data-s="oldest" title="Drop the oldest turns first">Oldest turns</button><button type="button" data-s="passages" title="Drop the lowest-ranked passages first">Passages</button><button type="button" data-s="none" title="Cut nothing and send it anyway">Nothing</button></span></label>
          <p class="note" id="cStratNote"></p>
          <p class="note">The model itself always runs with an 8k window; smaller sizes here are a budget the server enforces, so you can reach the limit in two or three turns.</p>
        </div>
      </div>
    </div>`;
  const $ = id => root.querySelector('#' + id);
  const NOTES = {oldest: 'Keeps the documents, forgets the start of the conversation first. Follow-ups about early turns stop working.',
    passages: 'Keeps the conversation, drops the lowest-ranked passages first. Answers get less grounded.',
    none: 'Sends everything. Over the window, a real runtime silently loses the start of the prompt, often the instructions.'};

  function syncControls(){
    const c = AA.ctx;
    root.querySelectorAll('[data-w]').forEach(b => b.setAttribute('aria-pressed', +b.dataset.w === c.budget));
    root.querySelectorAll('[data-r]').forEach(b => b.setAttribute('aria-pressed', +b.dataset.r === c.reserve));
    root.querySelectorAll('[data-s]').forEach(b => b.setAttribute('aria-pressed', b.dataset.s === c.strategy));
    $('cStratNote').textContent = NOTES[c.strategy];
    $('cMem').checked = c.memory;
  }
  root.addEventListener('click', e => {
    const b = e.target.closest('[data-w],[data-r],[data-s]'); if (!b) return;
    if (b.dataset.w) AA.ctx.budget = +b.dataset.w;
    if (b.dataset.r) AA.ctx.reserve = +b.dataset.r;
    if (b.dataset.s) AA.ctx.strategy = b.dataset.s;
    AA.saveCtx(); syncControls();
  });
  $('cMem').addEventListener('change', e => { AA.ctx.memory = e.target.checked; AA.saveCtx(); });
  $('cNew').addEventListener('click', () => { AA.newChat(); turns.length = 0; byRid.clear(); renderAll(); });
  $('cAsk').addEventListener('submit', e => { e.preventDefault(); const q = $('cQ').value.trim(); if (q){ $('cQ').value = ''; AA.ask(q); } });

  function byKind(plan){
    const out = {};
    for (const p of plan.parts) if (!p.dropped) out[p.kind] = (out[p.kind] || 0) + p.tokens;
    return out;
  }

  // the same picture, small, under Generation on the Pipeline tab
  window.ctxRenderMini = () => renderMini();
  function renderMini(){
    const el = document.getElementById('ctxMini'), t = turns[turns.length - 1];
    if (!el || !t) return;
    const p = t.plan, k = byKind(p), cut = p.parts.filter(x => x.dropped);
    el.innerHTML = `<p class="note mono" style="margin:0 0 6px">~${n(p.used)} of ${n(p.available)} usable tokens (estimated) · window ${n(p.window)}, ${n(p.reserve)} kept for the answer${t.real ? ` · Ollama counted ${n(t.real)}` : ''}</p>
      <div class="grid-tok mini" style="grid-template-columns:repeat(64,1fr)">${gridCells(p)}</div>
      <ul class="klegend">${KINDS.map(([kk, l, c]) => kk === 'reserve' ? `<li><span class="kdot ${c} hatch"></span>${l} · ${n(p.reserve)}</li>` : k[kk] ? `<li><span class="kdot ${c}"></span>${l} · ${n(k[kk])}</li>` : '').join('')}</ul>
      ${cut.length ? `<p class="note" style="margin:8px 0 0">Cut to fit: ${cut.map(x => esc(x.label)).join(' · ')}</p>` : p.over ? `<p class="err" style="margin:8px 0 0">${n(p.over)} tokens over the window, and nothing was cut.</p>` : ''}`;
  }

  function gridCells(p){
    const cells = Math.ceil(p.window / CELL), kept = p.parts.filter(x => !x.dropped);
    const seq = [];
    for (const part of kept){ const c = Math.max(1, Math.round(part.tokens / CELL)); for (let i = 0; i < c; i++) seq.push({cls: K[part.kind].cls, title: `${part.label}: ${n(part.tokens)} tokens`}); }
    const reserve = Math.round(p.reserve / CELL), total = Math.max(cells, seq.length + reserve), startRes = Math.max(seq.length, cells - reserve);
    let html = '';
    for (let i = 0; i < total; i++){
      const over = i >= cells ? ' style="outline:1.5px solid #b0443c"' : '';
      if (i < seq.length) html += `<i class="${seq[i].cls} f" data-tip="${esc(seq[i].title)}"${over}></i>`;
      else if (i >= startRes && i < startRes + reserve) html += `<i class="k5 f hatch" data-tip="Kept free for the answer: ${n(p.reserve)} tokens"${over}></i>`;
      else html += '<i data-tip="Free"></i>';
    }
    return html;
  }

  function renderCurrent(){
    const t = turns[turns.length - 1];
    if (!t){ $('cGrid').innerHTML = ''; return; }
    const p = t.plan, cells = Math.ceil(p.window / CELL), kept = p.parts.filter(x => !x.dropped);
    const seq = [];
    for (const part of kept){ const c = Math.max(1, Math.round(part.tokens / CELL)); for (let i = 0; i < c; i++) seq.push({cls: K[part.kind].cls, title: `${part.label}: ${n(part.tokens)} tokens`}); }
    const reserve = Math.round(p.reserve / CELL);
    const total = Math.max(cells, seq.length + reserve);
    const startRes = Math.max(seq.length, cells - reserve);
    let html = '';
    for (let i = 0; i < total; i++){
      const over = i >= cells;
      if (i < seq.length) html += `<i class="${seq[i].cls} f" data-tip="${esc(seq[i].title)}"${over ? ' style="outline:1.5px solid #b0443c"' : ''}></i>`;
      else if (i >= startRes && i < startRes + reserve) html += `<i class="k5 f hatch" data-tip="Kept free for the answer: ${n(p.reserve)} tokens"${over ? ' style="outline:1.5px solid #b0443c"' : ''}></i>`;
      else html += `<i data-tip="Free"></i>`;
    }
    const g = $('cGrid'); g.style.gridTemplateColumns = `repeat(32, 1fr)`; g.innerHTML = html;
    const kinds = byKind(p);
    $('cTitle').textContent = `Turn ${turns.length}: ${t.q ? '“' + t.q.slice(0, 70) + (t.q.length > 70 ? '…' : '') + '”' : 'the latest question'}`;
    $('cSum').textContent = `~${n(p.used)} of ${n(p.available)} usable tokens, estimated (window ${n(p.window)} − ${n(p.reserve)} for the answer)${t.real ? ` · Ollama counted ${n(t.real)}` : ''}`;
    $('cLegend').innerHTML = KINDS.map(([k, l, c]) => k === 'reserve' ? `<li><span class="kdot ${c} hatch"></span>${l} · ${n(p.reserve)}</li>` : kinds[k] ? `<li><span class="kdot ${c}"></span>${l} · ${n(kinds[k])}</li>` : '').join('');
    const cut = p.parts.filter(x => x.dropped);
    $('cCut').innerHTML = cut.length ? `<p class="note" style="margin:10px 0 0">Cut to fit (${p.strategy === 'oldest' ? 'oldest turns first' : 'lowest-ranked passages first'}):</p>
      <ul class="cut-list">${cut.map(x => `<li><span class="kdot ${K[x.kind].cls}"></span><s>${esc(x.label)}</s><span class="note">${n(x.tokens)} tokens · ${esc(x.why || '')}</span></li>`).join('')}</ul>`
      : p.over ? `<p class="err" style="margin:10px 0 0">${n(p.over)} tokens over budget and nothing was cut. In a real ${n(p.window)}-token window the start of the prompt would be lost.</p>` : '';
    $('cTable').innerHTML = `<table class="t"><thead><tr><th>Part</th><th class="num">Tokens (est.)</th><th>Status</th></tr></thead><tbody>${p.parts.map(x =>
      `<tr><td><span class="kdot ${K[x.kind].cls}"></span> ${esc(x.label)}</td><td class="num">${n(x.tokens)}</td><td>${x.dropped ? 'cut' : 'sent'}</td></tr>`).join('')}</tbody></table>`;
  }

  function renderTurns(){
    if (!turns.length) return;
    const max = Math.max(...turns.map(t => Math.max(t.plan.window, t.plan.used + t.plan.reserve)));
    $('cTurns').innerHTML = turns.map((t, i) => {
      const k = byKind(t.plan);
      const segs = KINDS.slice(0, 4).filter(([kk]) => k[kk]).map(([kk, l, c]) => `<i class="${c}" style="width:${k[kk] / max * 100}%" data-tip="${l}: ${n(k[kk])} tokens"></i>`).join('');
      const cut = t.plan.parts.filter(x => x.dropped).length;
      return `<li><span class="mono note">turn ${i + 1}</span><div class="bar" style="background:none">${segs}${t.real ? `<span class="real" style="left:${t.real / max * 100}%" data-tip="Ollama counted ${n(t.real)} prompt tokens"></span>` : ''}
        <span class="real" style="left:${t.plan.window / max * 100}%;background:#b0443c;width:1px" data-tip="Window: ${n(t.plan.window)}"></span></div>
        <span class="note mono">${n(t.real || t.plan.used)} tok${cut ? ` · ${cut} cut` : ''}</span></li>`;
    }).join('');
  }

  function renderChart(){
    // Ollama's real prompt count when it reported one, else the server's estimate
    const pts = turns.filter(t => t.ttft != null).map(t => ({...t, real: t.real || t.plan.used}));
    if (pts.length < 1){
      const answered = turns.filter(t => t.answered).length;
      $('cChart').innerHTML = `<p class="note">${answered ? `No timing came back for ${answered === 1 ? 'this answer' : `these ${answered} answers`} (generation switched off or failed).` : turns.length ? 'Appears when this answer is written.' : 'Appears after the first answer.'}</p>`; return;
    }
    const W = 620, H = 200, L = 52, B = 30, T = 10, R = 12;
    const xmax = Math.max(1000, ...pts.map(p => p.real)) * 1.1, ymax = Math.max(500, ...pts.map(p => p.ttft)) * 1.15;
    const x = v => L + v / xmax * (W - L - R), y = v => H - B - v / ymax * (H - B - T);
    const ticks = (m, c) => Array.from({length: c + 1}, (_, i) => m / c * i);
    $('cChart').innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Prompt tokens against time to first token">
      ${ticks(ymax, 3).map(v => `<line class="ax" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke-opacity=".5"/><text x="${L - 6}" y="${y(v) + 3}" text-anchor="end">${(v / 1000).toFixed(1)}s</text>`).join('')}
      ${ticks(xmax, 4).map(v => `<text x="${x(v)}" y="${H - 10}" text-anchor="middle">${Math.round(v).toLocaleString()}</text>`).join('')}
      <text x="${W - R}" y="${H - B - 4}" text-anchor="end">prompt tokens →</text>
      ${pts.map((p, i) => `<circle class="dotm k1" cx="${x(p.real)}" cy="${y(p.ttft)}" r="5" data-tip="Turn ${turns.findIndex(t => t.rid === p.rid) + 1}: ${n(p.real)} tokens, first token after ${(p.ttft / 1000).toFixed(2)} s"/><circle cx="${x(p.real)}" cy="${y(p.ttft)}" r="12" fill="transparent" data-tip="Turn ${turns.findIndex(t => t.rid === p.rid) + 1}: ${n(p.real)} tokens, first token after ${(p.ttft / 1000).toFixed(2)} s"/>`).join('')}
    </svg>`;
  }

  function renderConvo(){
    $('cConvo').innerHTML = AA.history.length ? AA.history.map(m => `<p class="${m.role === 'user' ? 'u' : ''}">${esc(m.content.slice(0, 220))}${m.content.length > 220 ? '…' : ''}</p>`).join('')
      : `<p class="note">${AA.ctx.memory ? 'Memory is on: each answer is sent back with the next question.' : 'Memory is off: every question starts fresh.'}</p>`;
    $('cConvo').scrollTop = 1e6;
  }
  function renderAll(){ syncControls(); renderCurrent(); renderTurns(); renderChart(); renderConvo(); renderMini(); }

  root.addEventListener('mouseover', e => {
    const el = e.target.closest('[data-tip]');
    if (!tip){ tip = document.createElement('div'); tip.className = 'tip'; document.body.appendChild(tip); }
    if (!el){ tip.classList.remove('on'); return; }
    tip.textContent = el.dataset.tip; const r = el.getBoundingClientRect();
    tip.style.left = Math.min(innerWidth - 290, r.left) + 'px'; tip.style.top = (r.bottom + 6) + 'px'; tip.classList.add('on');
  });
  root.addEventListener('mouseleave', () => tip?.classList.remove('on'));

  AA.on(ev => {
    if (ev.node === 'ui'){ if (['ctx', 'history', 'view'].includes(ev.state)) renderAll(); return; }
    if (ev.node === 'context' && ev.state === 'plan'){
      const t = {rid: ev.rid, plan: ev, q: null}; turns.push(t); byRid.set(ev.rid, t);
      renderAll();
    }
    if (ev.node === 'client' && ev.state === 'start'){ /* question text arrives with the chat */ }
    if (ev.node === 'generate' && ev.state === 'first_token' && byRid.has(ev.rid)) byRid.get(ev.rid).first = ev.ms;
    if (ev.node === 'generate' && (ev.state === 'end' || ev.state === 'skip' || ev.state === 'error') && byRid.has(ev.rid)){
      const t = byRid.get(ev.rid); t.answered = true; t.real = ev.prompt_tokens || null; t.ttft = ev.ttft_ms ?? t.first ?? null; renderAll();
    }
  });
  // the question text: the chat pushes history after each answer; take the last user message
  AA.on(ev => { if (ev.node === 'ui' && ev.state === 'history' && turns.length){ const u = [...AA.history].reverse().find(m => m.role === 'user'); if (u && !turns[turns.length - 1].q) turns[turns.length - 1].q = u.content; renderAll(); } });
  syncControls();
})();
