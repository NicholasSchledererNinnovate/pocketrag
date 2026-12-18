// Challenges tab: preset exercises. Opening one sets the lab up (knowledge base, search type, switches,
// context budget, a starter question), and a banner checks each step against the live event stream,
// so you never mark your own work. The challenges themselves are JSON files in pocketrag/challenges/.
(() => {
  const root = document.querySelector('[data-view="challenges"]');
  const bar = document.getElementById('chbar');
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const NO_ANSWER = "i don't know based on the provided documents";
  const LEVEL = {starter: 'Starter', intermediate: 'Intermediate', advanced: 'Advanced'};

  let list = [];
  // progress: {challenge id: [indexes of the steps passed]}, kept in this browser
  const done = JSON.parse(localStorage.getItem('aa.ch.done') || '{}');
  const saveDone = () => localStorage.setItem('aa.ch.done', JSON.stringify(done));
  let active = +localStorage.getItem('aa.ch.active') || null;
  let hintsShown = 0, verdict = null, lastCompare = null;
  const plans = new Map(), toolCalls = new Map();

  const byId = id => list.find(c => c.id === id);
  const stepsDone = c => new Set(done[c.id] || []);
  const isDone = c => stepsDone(c).size >= c.steps.length;
  const currentStep = c => c.steps.findIndex((_, i) => !stepsDone(c).has(i));

  // ---- checks ----------------------------------------------------------------------
  // Each returns {ok, why}: why says what was seen, so a miss teaches something too.
  const abstained = text => (text || '').toLowerCase().replace(/[’‘]/g, "'").includes(NO_ANSWER);
  const page = h => h ? `${h.source}${h.section ? ' (' + h.section.split(' > ').pop() + ')' : ''}` : 'nothing';
  const CHECKS = {
    abstain: ({chat}) => abstained(chat.text)
      ? {ok: true, why: 'It said it doesn\'t know instead of guessing.'}
      : {ok: false, why: `It answered${chat.citations.length ? ', citing ' + chat.citations.map(n => '[' + n + ']').join(' ') : ''}. Try something further from the docs.`},
    starved: ({chat, plan}) => {
      const cut = (plan?.parts || []).filter(p => p.kind === 'passage' && p.dropped).length;
      if (!cut) return {ok: false, why: 'No passages were cut. The window was big enough for all of them.'};
      if (chat.citations.length) return {ok: false, why: `${cut} passage${cut > 1 ? 's were' : ' was'} cut, but the answer still cited what was left. Cut more: lower the window or raise the room for the answer.`};
      return {ok: true, why: `${cut} passage${cut > 1 ? 's were' : ' was'} cut, and the answer had nothing to cite.`};
    },
    fed: ({chat, plan}) => {
      if ((plan?.parts || []).some(p => p.dropped)) return {ok: false, why: 'Something was still cut. Raise the context window in the Context window tab.'};
      if (!chat.citations.length) return {ok: false, why: 'Nothing was cut, but the answer didn\'t cite a passage. Ask a question the docs answer.'};
      return {ok: true, why: `Nothing was cut, and the answer cited ${chat.citations.map(n => '[' + n + ']').join(' ')}.`};
    },
    ungrounded: ({chat}) => {
      if (chat.sent > 0) return {ok: false, why: `The model was sent ${chat.sent} passage${chat.sent > 1 ? 's' : ''}. Switch "Passages in the prompt" off (Reset does that).`};
      if (!chat.text || abstained(chat.text)) return {ok: false, why: 'It didn\'t answer. Ask something well known about FastAPI.'};
      return {ok: true, why: 'It answered with no passages, so nothing on the page backs up a single claim.'};
    },
    tools: ({calls}, check) => {
      const missing = check.names.filter(n => !calls.has(n));
      return missing.length
        ? {ok: false, why: calls.size ? `It called ${[...calls].join(', ')} but not ${missing.join(', ')}.` : 'It didn\'t call any tool. Is the Tools switch on?'}
        : {ok: true, why: `One question, ${calls.size} tools: ${[...calls].join(', ')}.`};
    },
    keyword_only: ({cmp}) => {
      const top = cmp.keyword[0];
      if (!top) return {ok: false, why: 'Keyword search found nothing. Use words from the docs.'};
      const rank = cmp.dense.findIndex(d => d.source === top.source);
      return rank < 0
        ? {ok: true, why: `Keyword search's #1 is ${page(top)}. Vector search's top 5 doesn't have that page at all.`}
        : {ok: false, why: `Keyword search's #1 is ${page(top)}, but vector search has that page at #${rank + 1}.`};
    },
    searches_disagree: ({cmp}) => {
      const k = cmp.keyword[0], d = cmp.dense[0], h = cmp.hybrid[0];
      if (!k || !d) return {ok: false, why: 'One of the searches found nothing.'};
      if (k.source === d.source) return {ok: false, why: `Both put ${page(k)} first. Find a question that splits them.`};
      const side = h?.source === k.source ? 'keyword search' : h?.source === d.source ? 'vector search' : 'neither';
      return {ok: true, why: `Keyword picked ${page(k)}, vector picked ${page(d)}, and hybrid sided with ${side}: ${page(h)}. Row 7 of the Pipeline shows the sums.`};
    },
  };
  const COMPARE = new Set(['keyword_only', 'searches_disagree']);

  function judge(input){
    const c = byId(active); if (!c) return;
    const i = currentStep(c); if (i < 0) return;
    const step = c.steps[i], f = CHECKS[step.check.type];
    if (!f || COMPARE.has(step.check.type) !== !!input.cmp) return;
    verdict = f(input, step.check);
    if (verdict.ok){ done[c.id] = [...stepsDone(c), i]; saveDone(); renderNav(); renderList(); }
    renderBar();
  }

  AA.on(ev => {
    if (ev.node === 'context' && ev.state === 'plan' && ev.rid) plans.set(ev.rid, ev);
    if (ev.node === 'tools' && ev.state === 'call' && ev.rid){
      if (!toolCalls.has(ev.rid)) toolCalls.set(ev.rid, new Set());
      toolCalls.get(ev.rid).add(ev.name);
    }
    if (ev.node === 'chat' && ev.state === 'done' && active)
      judge({chat: ev, plan: plans.get(ev.rid), calls: toolCalls.get(ev.rid) || new Set()});
    if (ev.node === 'ui' && ev.state === 'view') renderBar();
  });

  async function runCompare(question){
    const c = byId(active); if (!c || !question.trim()) return;
    const out = bar.querySelector('#chCmpOut');
    out.innerHTML = '<p class="note">Running both searches…</p>';
    try {
      const r = await fetch(`/compare?${new URLSearchParams({q: question, k: 5, collection: c.preset.collection})}`);
      if (!r.ok) throw new Error(r.status === 503 ? 'The embedding model is not reachable.' : 'Search failed (' + r.status + ').');
      lastCompare = await r.json();
      judge({cmp: lastCompare});
    } catch (e){ out.innerHTML = `<p class="err">${esc(e.message)}</p>`; }
  }

  // ---- setting the lab up -------------------------------------------------------------
  function apply(c){
    const p = c.preset;
    if (!localStorage.getItem('aa.ch.restore'))  // what to put back when you leave
      localStorage.setItem('aa.ch.restore', JSON.stringify({switches: AA.getSwitches(), ctx: {...AA.ctx}, collection: AA.collection}));
    AA.useCollection(p.collection);  // if the list isn't loaded yet, it is picked once it is
    AA.setSearch(p.search);
    AA.setSwitches(p.switches || {});
    Object.assign(AA.ctx, {budget: 8192, reserve: 512, strategy: 'oldest'}, p.ctx || {}); AA.saveCtx();
    AA.newChat();
    AA.setQuestion(COMPARE.has(c.steps[0].check.type) ? '' : p.question);
    verdict = null; lastCompare = null; hintsShown = 0;
  }
  function start(id){
    const c = byId(id); if (!c) return;
    if (active !== id){ active = id; localStorage.setItem('aa.ch.active', id); apply(c); }
    renderBar();
  }
  function leave(){
    const saved = JSON.parse(localStorage.getItem('aa.ch.restore') || 'null');
    if (saved){
      AA.setSwitches(saved.switches); AA.setSearch(saved.switches.vector && saved.switches.keyword ? 'hybrid' : saved.switches.vector ? 'dense' : 'keyword');
      Object.assign(AA.ctx, saved.ctx); AA.saveCtx();
      if (saved.collection) AA.useCollection(saved.collection);
    }
    localStorage.removeItem('aa.ch.restore'); localStorage.removeItem('aa.ch.active');
    active = null; verdict = null; renderBar();
    location.hash = '#/challenges';
  }
  // the router asks which view a challenge plays in
  AA.challengeView = id => { const c = byId(id); if (!c) return null; start(id); return c.preset.view; };

  // ---- drawing ------------------------------------------------------------------------
  function status(c){
    const n = stepsDone(c).size;
    return isDone(c) ? '<span class="chip on">Done</span>' : n ? `<span class="chip">Step ${n + 1} of ${c.steps.length}</span>` : '';
  }
  function renderList(){
    const n = list.filter(isDone).length;
    root.innerHTML = `
      <h1>Challenges</h1>
      <p class="lede">Short exercises that use the real system. Each one sets the lab up for you: the knowledge base, the search type,
        which parts are switched on, and a starting question. A bar at the top keeps the goal in view, gives hints if you want them,
        and checks the result by itself from what the system actually did. Your progress stays in this browser.</p>
      <div class="row-f" style="margin-bottom:16px"><span class="note">${n} of ${list.length} done</span>
        ${n ? '<button class="btn" type="button" id="chReset">Clear progress</button>' : ''}</div>
      <ol class="chlist">${list.map((c, i) => `
        <li class="card rise" style="--i:${i}">
          <div class="row-f" style="justify-content:space-between"><span class="note mono">#${c.id} · ${LEVEL[c.level]}</span>${status(c)}</div>
          <h3>${esc(c.title)}</h3>
          <p class="note">${esc(c.teaches)}</p>
          <p>${esc(c.goal)}</p>
          <p class="chscen"><b>In the real world:</b> ${esc(c.scenario.who)}. ${esc(c.scenario.story)}</p>
          <a class="btn ${isDone(c) ? '' : 'primary'}" href="#/challenge/${c.id}">${isDone(c) ? 'Try again' : stepsDone(c).size ? 'Continue' : 'Start'}</a>
        </li>`).join('')}</ol>
      <p class="note">Want to write one? Add a JSON file to <span class="mono">src/pocketrag/challenges/</span>: a goal, a preset, hints and a check per step.</p>`;
    root.querySelector('#chReset')?.addEventListener('click', () => { for (const k of Object.keys(done)) delete done[k]; saveDone(); renderList(); renderNav(); renderBar(); });
  }
  function renderNav(){
    const s = document.querySelector('[data-route="challenges"] small');
    if (s && list.length) s.textContent = `${list.filter(isDone).length} of ${list.length} done`;
  }
  function renderBar(){
    const c = byId(active);
    bar.hidden = !c; document.body.classList.toggle('in-challenge', !!c);
    if (!c) { bar.innerHTML = ''; return; }
    const sd = stepsDone(c), cur = currentStep(c), finished = cur < 0;
    const cmpStep = !finished && COMPARE.has(c.steps[cur].check.type);
    const next = list.find(x => x.id > c.id && !isDone(x)) || list.find(x => !isDone(x) && x.id !== c.id);
    bar.innerHTML = `
      <div class="chhead">
        <span class="note mono">Challenge ${c.id} of ${list.length}</span>
        <b>${esc(c.title)}</b>
        <span class="chbtns">
          <button class="btn" type="button" id="chAgain" title="Set the lab up for this challenge again">Reset</button>
          <button class="btn" type="button" id="chLeave" title="Put your own settings back">Leave</button>
        </span>
      </div>
      <details class="chscen"${sd.size || finished ? '' : ' open'}><summary><b>The scenario:</b> ${esc(c.scenario.who)}</summary>
        <p>${esc(c.scenario.story)}</p></details>
      <p class="chgoal">${esc(c.goal)}</p>
      <ol class="chsteps">${c.steps.map((s, i) => `<li class="${sd.has(i) ? 'ok' : i === cur ? 'now' : ''}">${esc(s.text)}</li>`).join('')}</ol>
      ${cmpStep ? `<form class="row-f" id="chCmp"><input type="text" id="chCmpQ" style="flex:1" maxlength="2000" value="${esc(c.preset.question)}" aria-label="Question to test">
        <button class="btn primary" type="submit">Test both searches</button></form><div id="chCmpOut">${lastCompare ? cmpTable(lastCompare) : ''}</div>` : ''}
      ${verdict ? `<p class="chverdict ${verdict.ok ? 'ok' : 'no'}" role="status">${verdict.ok ? '✓ ' : 'Not yet. '}${esc(verdict.why)}</p>` : ''}
      ${finished ? `<div class="chwin"><b>Challenge complete.</b> <span>${esc(c.scenario.lesson)}</span> <span class="note">${esc(c.why)}</span>
          ${next ? `<a class="btn primary" href="#/challenge/${next.id}">Next: ${esc(next.title)}</a>` : '<a class="btn" href="#/challenges">All challenges</a>'}</div>`
        : `<div class="chhints">${c.hints.slice(0, hintsShown).map((h, i) => `<p class="note"><b>Hint ${i + 1}.</b> ${esc(h)}</p>`).join('')}
          ${hintsShown < c.hints.length ? `<button class="btn" type="button" id="chHint">${hintsShown ? 'Another hint' : 'Show a hint'}</button>` : ''}
          <details><summary class="note">Why this matters</summary><p class="note">${esc(c.why)}</p></details></div>`}`;
    bar.querySelector('#chAgain').addEventListener('click', () => { apply(c); renderBar(); location.hash = '#/challenge/' + c.id; AA.route(); });
    bar.querySelector('#chLeave').addEventListener('click', leave);
    bar.querySelector('#chHint')?.addEventListener('click', () => { hintsShown++; renderBar(); });
    bar.querySelector('#chCmp')?.addEventListener('submit', e => { e.preventDefault(); runCompare(bar.querySelector('#chCmpQ').value); });
  }
  function cmpTable(r){
    const col = (name, hits) => `<div><h4>${name}</h4><ol>${hits.map(h => `<li title="${esc(h.section || '')}"><span class="mono">${esc(h.source)}</span></li>`).join('') || '<li class="note">nothing</li>'}</ol></div>`;
    return `<div class="chcmp">${col('Keyword', r.keyword)}${col('Vector', r.dense)}${col('Hybrid', r.hybrid)}</div>`;
  }

  fetch('/challenges').then(r => r.json()).then(j => {
    list = j.challenges; renderList(); renderNav();
    if (!byId(active)){ active = null; localStorage.removeItem('aa.ch.active'); }
    if (/^#\/challenge\//.test(location.hash)) AA.route(); else renderBar();
  }).catch(() => { root.innerHTML = '<h1>Challenges</h1><p class="err">Could not load the challenges.</p>'; });
})();
