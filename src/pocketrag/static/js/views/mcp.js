// Tools (MCP) tab: a real MCP server, custom tools, and the live message sequence of a tool-calling run.
(() => {
  const root = document.querySelector('[data-view="mcp"]');
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const LANE = {user: 0, host: 1, model: 2, server: 3};
  const KIND = {spawn: 'sys', exit: 'sys', rpc: 'rpc', result: 'rpc', notify: 'rpc', convert: 'sys', append: 'sys',
    template: 'model', 'model-request': 'model', 'model-response': 'model', answer: 'user', error: 'bad', ask: 'user'};
  let tools = [], custom = [], offered = new Set(JSON.parse(localStorage.getItem('aa.mcp.off') || '[]')), running = false, events = [], open = new Set();
  const EXAMPLES = ['What is 37 × 91, and what is the weather in Sydney?', 'Search the docs: what does the fusion step do?',
    'Remind me to call Sam tomorrow at 9am', 'Book a demo with Alex on Friday at 2pm, then show my week'];

  root.innerHTML = `
    <h1>Tools (MCP)</h1>
    <p class="lede">A model can't do anything by itself: it only writes text. With tools, the app tells the model which tools exist, the model
      writes "call this tool with these arguments", and the app makes the call and hands back the result. MCP (Model Context Protocol) is the
      standard way for apps to discover and call tools. Here the API starts a real MCP server as its own process and talks JSON-RPC to it
      over stdin/stdout, while the model runs in Ollama.</p>
    <div class="cols mcpcols">
      <div class="ctl">
        <div><h2>Tools the MCP server offers</h2><ul class="toollist" id="mTools"><li class="note">Asking the server with tools/list…</li></ul>
          <p class="note">Unticked tools aren't offered to the model. Fewer tools means a shorter prompt and fewer wrong choices. The ticked tools (except search_docs) are also offered to the model in the Pipeline chat, as the Tools step.</p></div>
        <details class="card" id="mNewWrap"><summary><b>Add a custom tool</b></summary>
          <form class="form" id="mNew" style="margin-top:10px">
            <label>Name<input type="text" id="mName" placeholder="get_order_status" required pattern="[a-zA-Z][a-zA-Z0-9_-]{0,47}"></label>
            <label>Description: the model reads this to decide when to call it<textarea id="mDesc" rows="2" required placeholder="Look up the delivery status of a customer order by its order number."></textarea></label>
            <div><span class="note">Arguments</span><div class="params" id="mParams"></div><button class="btn" type="button" id="mAddP" style="margin-top:6px">Add argument</button></div>
            <label>What it returns. {argument} is filled in<textarea id="mResp" rows="2" placeholder="Order {order_id} shipped yesterday and arrives Friday."></textarea></label>
            <button class="btn primary" type="submit">Save tool</button>
            <p class="note">The server reads custom tools on every request, so it appears immediately. The response is canned, which keeps the focus on the protocol.</p>
          </form></details>
        <div class="card plan"><h2>Reminders and calendar</h2>
          <p class="note">What the planner tools have saved. Ask the chat "remind me to…" or "book … on Friday at 2pm".</p>
          <div id="mPlan"><p class="note">Loading…</p></div></div>
      </div>
      <div>
        <form class="row-f" id="mAsk"><input type="text" id="mQ" placeholder="Ask something a tool could help with" style="flex:1" maxlength="2000">
          <button class="btn primary" type="submit" id="mGo">Run</button></form>
        <div class="row-f" style="margin:8px 0 4px">${EXAMPLES.map(e => `<button class="btn" type="button" data-ex="${esc(e)}">${esc(e)}</button>`).join('')}</div>
        <div class="kindkey"><span><i style="background:var(--idx)"></i>JSON-RPC over stdio (MCP)</span><span><i style="background:var(--mdl)"></i>HTTP to Ollama</span><span><i style="background:var(--app)"></i>you</span><span><i style="background:var(--muted)"></i>inside the host</span></div>
        <div class="stats" id="mStats" style="margin:14px 0 4px"></div>
        <div class="seq"><div class="lanes">
          <div>You<small>browser</small></div><div>Host<small>pocketrag API container</small></div>
          <div>Model<small>Ollama · GPU</small></div><div>MCP server<small>child process · stdio</small></div></div>
          <div class="seqbody empty" id="mSeq"><p class="note" style="text-align:center;padding:30px 0">Run a question to see every message between the four parties. Click a message to see its exact JSON.</p></div>
        </div>
      </div>
    </div>`;
  const $ = id => root.querySelector('#' + id);

  async function loadTools(){
    try {
      const r = await fetch('/mcp/tools'); const j = await r.json();
      if (!r.ok) throw new Error(j.detail || 'error');
      tools = j.tools; custom = j.custom;
      renderTools();
    } catch (e){ $('mTools').innerHTML = `<li class="err">${esc(e.message)}</li>`; }
  }
  function renderTools(){
    $('mTools').innerHTML = tools.map((t, i) => `<li class="rise" style="--i:${i}">
      <label><input type="checkbox" data-tool="${esc(t.name)}" ${offered.has(t.name) ? '' : 'checked'}>${esc(t.name)}${t.custom ? ' <span class="chip">custom</span>' : ''}</label>
      <p>${esc(t.description)}</p>
      <details><summary>input schema</summary><pre>${esc(JSON.stringify(t.inputSchema, null, 2))}</pre></details>
      ${t.custom ? `<button class="btn danger" type="button" data-del="${esc(t.name)}" style="justify-self:start">Remove</button>` : ''}</li>`).join('');
  }
  $('mTools').addEventListener('change', e => {
    const n = e.target.dataset.tool; if (!n) return;
    e.target.checked ? offered.delete(n) : offered.add(n);
    localStorage.setItem('aa.mcp.off', JSON.stringify([...offered]));
  });
  $('mTools').addEventListener('click', async e => {
    const n = e.target.dataset?.del; if (!n) return;
    await saveCustom(custom.filter(t => t.name !== n));
  });
  async function saveCustom(list){
    const r = await fetch('/mcp/custom', {method: 'PUT', headers: {'content-type': 'application/json'}, body: JSON.stringify(list)});
    const j = await r.json();
    if (!r.ok){ alert(typeof j.detail === 'string' ? j.detail : 'Check the tool: ' + JSON.stringify(j.detail?.[0]?.msg || j.detail)); return false; }
    await loadTools(); return true;
  }
  const paramRow = () => { const d = document.createElement('div'); d.className = 'pr';
    d.innerHTML = `<input type="text" placeholder="order_id" aria-label="Argument name"><select aria-label="Type"><option>string</option><option>number</option><option>integer</option><option>boolean</option></select>
      <input type="text" placeholder="what it means" aria-label="Argument description"><button class="btn" type="button" aria-label="Remove argument">×</button>`;
    d.querySelector('button').onclick = () => d.remove(); $('mParams').appendChild(d); };
  $('mAddP').addEventListener('click', paramRow); paramRow();
  $('mNew').addEventListener('submit', async e => {
    e.preventDefault();
    const props = {}, req = [];
    $('mParams').querySelectorAll('.pr').forEach(r => { const [n, t, d] = r.querySelectorAll('input,select'); if (n.value.trim()){ props[n.value.trim()] = {type: t.value, description: d.value}; req.push(n.value.trim()); } });
    const tool = {name: $('mName').value.trim(), description: $('mDesc').value.trim(), inputSchema: {type: 'object', properties: props, required: req}, response: $('mResp').value};
    if (await saveCustom([...custom.filter(t => t.name !== tool.name), tool])){ $('mNew').reset(); $('mParams').innerHTML = ''; paramRow(); }
  });

  // ---- sequence diagram -------------------------------------------------------------
  function rowHTML(ev, i){
    const a = LANE[ev.from] ?? 1, b = LANE[ev.to] ?? 1, cls = ev.error ? 'bad' : KIND[ev.kind] || 'sys';
    const lo = Math.min(a, b), hi = Math.max(a, b);
    const meta = [ev.t != null ? (ev.t / 1000).toFixed(2) + ' s' : '', ev.ms ? 'took ' + (ev.ms >= 1000 ? (ev.ms / 1000).toFixed(1) + ' s' : Math.round(ev.ms) + ' ms') : '',
      ev.usage?.prompt_tokens ? ev.usage.prompt_tokens + ' prompt tokens' : ''].filter(Boolean).join(' · ');
    const shape = a === b
      ? `<div class="loop" style="left:${(a + .5) * 25}%"></div>`
      : `<div class="arrow ${b > a ? 'r' : 'l'}" style="margin-left:${(lo + .5) * 25}%;width:${(hi - lo) * 25}%"></div>`;
    const self = a === b, lblL = self ? (a + .5) * 25 + 3 : (lo + .5) * 25, lblW = self ? 44 : (hi - lo) * 25;
    return `<div class="msgrow ${cls}" data-i="${i}">
      <div class="lbl${self ? ' side' : ''}" style="margin-left:${lblL}%;width:${lblW}%" role="button" tabindex="0" aria-expanded="${open.has(i)}">${esc(ev.title)}<br><small>${esc(meta)}</small></div>${shape}</div>
      ${open.has(i) && ev.payload != null ? `<div class="payload"><pre>${esc(typeof ev.payload === 'string' ? ev.payload : ev.payload.template ?? JSON.stringify(ev.payload, null, 2))}</pre></div>` : ''}
      ${ev.kind === 'answer' && ev.payload?.text ? `<div class="answerbox">${esc(ev.payload.text)}</div>` : ''}`;
  }
  function pendingHTML(){
    const last = events[events.length - 1];
    if (!running || !last || !['rpc', 'model-request', 'ask'].includes(last.kind)) return '';
    return `<div class="msgrow ${KIND[last.kind]}"><div class="pending" style="left:${(LANE[last.to] + .5) * 25}%"></div>
      <div class="lbl side" style="margin-left:${(LANE[last.to] + .5) * 25 + 2}%;width:30%"><small>${last.to === 'model' ? 'the model is reading and thinking…' : 'working…'}</small></div></div>`;
  }
  function render(){
    $('mSeq').innerHTML = events.map(rowHTML).join('') + pendingHTML();
    $('mSeq').classList.toggle('empty', !events.length);
    const req = events.filter(e => e.kind === 'model-request').length, calls = events.filter(e => e.kind === 'rpc' && e.title.startsWith('tools/call')).length;
    const toks = events.filter(e => e.usage).map(e => e.usage.prompt_tokens);
    const off = tools.filter(t => !offered.has(t.name)).length;
    $('mStats').innerHTML = events.length ? `<div class="stat"><b>${off}</b><span>tools offered</span></div><div class="stat"><b>${req}</b><span>model calls</span></div>
      <div class="stat"><b>${calls}</b><span>tool calls</span></div><div class="stat"><b>${toks.length ? toks.join(' → ') : '…'}</b><span>prompt tokens per model call</span></div>
      <div class="stat"><b>${events.length ? (events[events.length - 1].t / 1000).toFixed(1) + ' s' : ''}</b><span>total</span></div>` : '';
  }
  $('mSeq').addEventListener('click', e => { const r = e.target.closest('.msgrow .lbl'); if (!r) return; const i = +r.parentElement.dataset.i; open.has(i) ? open.delete(i) : open.add(i); render(); });
  $('mSeq').addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('.lbl')){ e.preventDefault(); e.target.click(); } });

  async function run(question){
    if (running) return;
    running = true; $('mGo').disabled = true; open = new Set(); events = [{t: 0, from: 'user', to: 'host', kind: 'ask', title: question, payload: {question}}];
    render();
    try {
      const res = await fetch('/mcp/run', {method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({question, tools: tools.filter(t => !offered.has(t.name)).map(t => t.name), collection: AA.collection})});
      if (!res.ok) throw new Error('Server error ' + res.status);
      const reader = res.body.getReader(), dec = new TextDecoder(); let buf = '';
      for (;;){
        const {value, done} = await reader.read(); if (done) break;
        buf += dec.decode(value, {stream: true}); let i;
        while ((i = buf.indexOf('\n')) >= 0){ const line = buf.slice(0, i); buf = buf.slice(i + 1); if (line.trim()){ events.push(JSON.parse(line)); render(); } }
      }
    } catch (e){ events.push({from: 'host', to: 'user', kind: 'error', title: e.message, error: true}); }
    finally { running = false; $('mGo').disabled = false; render(); }
  }
  $('mAsk').addEventListener('submit', e => { e.preventDefault(); const q = $('mQ').value.trim(); if (q) run(q); });
  root.addEventListener('click', e => { const b = e.target.closest('[data-ex]'); if (b){ $('mQ').value = b.dataset.ex; run(b.dataset.ex); } });

  let loaded = false;
  AA.on(ev => {
    if (ev.node === 'ui' && ev.state === 'view' && ev.view === 'mcp'){ loadPlan(); if (!loaded){ loaded = true; loadTools(); } }
    if ((ev.node === 'tools' && ev.state === 'end') || (ev.node === 'mcp' && ev.state === 'end')) loadPlan();
  });
  const when = iso => new Date(iso).toLocaleString(undefined, {weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit'});
  async function loadPlan(){
    let j; try { j = await fetch('/mcp/planner').then(r => r.json()); } catch { return; }
    const now = new Date().toISOString();
    const rs = j.reminders.filter(r => !r.done).sort((a, b) => a.at < b.at ? -1 : 1);
    const es = j.events.filter(e => e.end >= now).sort((a, b) => a.start < b.start ? -1 : 1);
    const row = (id, title, at, late) => `<li class="${late ? 'late' : ''}"><code>${esc(id)}</code><span>${esc(title)}</span><small>${esc(at)}</small></li>`;
    $('mPlan').innerHTML = `<h3>Reminders</h3>${rs.length ? `<ul class="planlist">${rs.map(r => row(r.id, r.text, when(r.at), r.at < now)).join('')}</ul>` : '<p class="note">None yet.</p>'}
      <h3>Coming up</h3>${es.length ? `<ul class="planlist">${es.map(e => row(e.id, e.title, when(e.start))).join('')}</ul>` : '<p class="note">Nothing in the calendar.</p>'}
      <p class="note">Times are in ${esc(j.tz)} on the server, shown here in your browser's time.</p>`;
  }
})();
