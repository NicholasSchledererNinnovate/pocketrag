// Knowledge base tab: collections of your own documents, uploads, chunks, and a test search.
(() => {
  const root = document.querySelector('[data-view="kb"]');
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const size = b => b < 1024 ? b + ' B' : b < 1048576 ? (b / 1024).toFixed(1) + ' KB' : (b / 1048576).toFixed(1) + ' MB';
  let sel = null, detail = null, file = null, chunks = null, live = null, hits = null, msg = '';
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  // Chunk text is Markdown: show bold, code and admonition headers as such, not as raw markup.
  const mdLite = t => esc(t)
    .replace(/^\/{3}\s*(\w+)\s*\|?\s*(.*)$/gm, (_, k, title) => `<b class="adm">${k[0].toUpperCase() + k.slice(1)}${title ? ': ' + title : ''}</b>`)
    .replace(/^\/{3}\s*$/gm, '')
    .replace(/^!!!\s*(\w+)\s*(?:&quot;(.*?)&quot;)?\s*$/gm, (_, k, title) => `<b class="adm">${k[0].toUpperCase() + k.slice(1)}${title ? ': ' + title : ''}</b>`)
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
    .replace(/`([^`\n]+)`/g, '<code>$1</code>');
  AA.mdLite = mdLite;
  const STEPS = [['extract', 'read'], ['chunk', 'chunk'], ['embed_docs', 'embed'], ['store', 'store']];

  root.innerHTML = `
    <h1>Knowledge base</h1>
    <p class="lede">The documents the chat answers from. Each collection has its own index: its files are split into chunks,
      each chunk is embedded, and both are stored in one SQLite file per collection. Upload your own files, watch them index,
      then pick the collection in the chat and ask about them.</p>
    <div class="cols kbcols">
      <div>
        <h2>Collections</h2>
        <ul class="colist" id="kbList"></ul>
        <form class="row-f" id="kbNew"><input type="text" id="kbName" placeholder="New collection name" maxlength="60" style="flex:1">
          <button class="btn" type="submit">Create</button></form>
        <p class="note" id="kbMsg" aria-live="polite"></p>
      </div>
      <div id="kbDetail"></div>
    </div>`;
  const $ = id => root.querySelector('#' + id);

  async function api(url, opts){
    const r = await fetch(url, opts);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : 'Server error ' + r.status);
    return j;
  }

  function renderList(){
    $('kbList').innerHTML = AA.collections.map((c, i) => `<li class="rise" style="--i:${i}"><button type="button" data-col="${esc(c.slug)}" aria-pressed="${c.slug === sel}">
      <span class="nm">${esc(c.name)}${c.slug === AA.collection ? '<span class="chip on">chat uses this</span>' : ''}</span>
      <span class="mt">${plural(c.files, 'file')} · ${plural(c.chunks, 'chunk')}${c.builtin ? ' · read-only' : ''}</span></button></li>`).join('');
  }

  async function open(slug){
    sel = slug; file = null; chunks = null; hits = null;
    renderList();
    try { detail = await api(`/kb/${slug}/files`); } catch (e){ detail = null; msg = e.message; }
    renderDetail();
  }

  function steps(f){
    const st = live?.files?.[f.name];
    if (!st || st.done) return f.indexed || st?.done ? '<span class="chip on">indexed</span>' : '<span class="chip warn">not indexed</span>';
    const i = STEPS.findIndex(s => s[0] === st.at);
    return `<span class="kbsteps">${STEPS.map((s, j) => `<i class="${st.done || j < i ? 'done' : j === i ? 'now' : ''}">${s[1]}</i>`).join('')}</span>`;
  }

  function renderDetail(){
    const el = $('kbDetail');
    if (!detail){ el.innerHTML = `<p class="note">${esc(msg || 'Pick a collection.')}</p>`; return; }
    const d = detail, ro = d.builtin;
    el.innerHTML = `
      <div class="card">
        <div class="row-f" style="justify-content:space-between">
          <div><h3>${esc(d.name)}</h3><span class="note mono">${esc(d.slug)} · ${plural(d.files, 'file')} · ${size(d.bytes)} · ${plural(d.chunks, 'chunk')}</span></div>
          <div class="row-f">
            <button class="btn ${d.slug === AA.collection ? '' : 'primary'}" type="button" id="kbUse" ${d.slug === AA.collection ? 'disabled' : ''}>${d.slug === AA.collection ? 'The chat uses this' : 'Use in the chat'}</button>
            <button class="btn" type="button" id="kbReindex">Rebuild index</button>
            ${ro ? '' : '<button class="btn danger" type="button" id="kbDel">Delete collection</button>'}
          </div>
        </div>
        <p class="note" id="kbLive" aria-live="polite">${esc(liveLine())}</p>
        <div class="drop ${ro ? 'off' : ''}" id="kbDrop">${ro
          ? 'The bundled FastAPI docs are read-only. Create a collection on the left to upload your own files.'
          : 'Drop .md, .txt, .rst or .pdf files here (up to 10 MB each), or <label class="btn" style="display:inline-block">choose files<input type="file" id="kbFile" multiple accept=".md,.markdown,.txt,.rst,.pdf" hidden></label>'}</div>
      </div>
      <div class="cols" style="grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);margin-top:18px">
        <div>
          <h2>Files</h2>
          ${d.items.length ? `<div style="overflow-x:auto"><table class="t"><thead><tr><th>File</th><th class="num">Size</th><th class="num">Chunks</th><th>Index</th>${ro ? '' : '<th></th>'}</tr></thead><tbody>
            ${d.items.map(f => `<tr data-pick="${esc(f.name)}" class="${f.name === file ? 'sel' : ''}"><td class="mono">${esc(f.name)}</td><td class="num">${size(f.bytes)}</td>
              <td class="num">${f.chunks}</td><td>${steps(f)}</td>${ro ? '' : `<td><button class="btn danger" type="button" data-rm="${esc(f.name)}" aria-label="Delete ${esc(f.name)}">Delete</button></td>`}</tr>`).join('')}
          </tbody></table></div><p class="note">Click a file to see the chunks it was split into.</p>` : '<p class="note">No files yet.</p>'}
        </div>
        <div>
          <h2>${file ? 'Chunks of ' + esc(file) : 'Test a search'}</h2>
          ${file ? chunkHTML() : searchHTML()}
        </div>
      </div>`;
    bind();
  }

  function chunkHTML(){
    if (!chunks) return '<p class="note">Loading…</p>';
    return `<p class="note">${plural(chunks.length, 'chunk')}. Each one is embedded separately; a search returns chunks, never whole files.
      <button class="btn" type="button" id="kbBack">Back to search</button></p>
      <div class="chunks">${chunks.map((c, i) => `<article class="rise" style="--i:${i}"><header><b>${esc(c.heading || '(no heading)')}</b><span>#${c.ordinal} · ${c.words} words</span></header>
        <pre>${mdLite(c.text)}</pre></article>`).join('')}</div>`;
  }
  function searchHTML(){
    return `<form class="row-f" id="kbSearch"><input type="text" id="kbQ" placeholder="Search this collection" style="flex:1"><button class="btn" type="submit">Search</button></form>
      ${hits ? (hits.length ? `<ol class="hitlist">${hits.map(h => `<li><span class="mono muted">${h.n}</span><span>${esc(h.section || h.source)}<br><span class="note mono">${esc(h.source)}</span></span><span class="mono note">${h.score.toFixed(4)}</span></li>`).join('')}</ol>`
        : '<p class="note">No passages matched.</p>') : '<p class="note">Hybrid search (meaning + keywords), the same retrieval the chat uses. No model is called.</p>'}`;
  }

  function liveLine(){
    if (!live) return '';
    if (live.error) return 'Indexing failed: ' + live.error;
    const n = Object.keys(live.files).length, done = Object.values(live.files).filter(f => f.done).length;
    if (live.running) return `Indexing ${done} of ${live.total ?? n} files${live.cur ? ' · now ' + live.cur : ''}…`;
    return live.summary ? `Last run: ${live.summary.added} files re-indexed, ${live.summary.unchanged} unchanged, ${live.summary.removed} removed · ${live.summary.total} chunks · ${(live.summary.ms / 1000).toFixed(1)} s` : '';
  }

  function bind(){
    $('kbUse')?.addEventListener('click', () => { AA.useCollection(sel); renderList(); renderDetail(); });
    $('kbReindex')?.addEventListener('click', () => reindex(true));
    $('kbDel')?.addEventListener('click', async () => {
      if (!confirm(`Delete the collection "${detail.name}" and its ${plural(detail.files, 'file')}? This can't be undone.`)) return;
      try { await api(`/kb/${sel}`, {method: 'DELETE'}); if (AA.collection === sel) AA.useCollection('fastapi-docs'); await AA.loadCollections(); open('fastapi-docs'); }
      catch (e){ setMsg(e.message); }
    });
    const drop = $('kbDrop');
    if (drop && !detail.builtin){
      drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('over'); });
      drop.addEventListener('dragleave', () => drop.classList.remove('over'));
      drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('over'); upload([...e.dataTransfer.files]); });
      $('kbFile')?.addEventListener('change', e => upload([...e.target.files]));
    }
    root.querySelectorAll('[data-rm]').forEach(b => b.addEventListener('click', async e => {
      e.stopPropagation();
      if (!confirm(`Delete ${b.dataset.rm} from this collection? This can't be undone.`)) return;
      try { await api(`/kb/${sel}/files/${encodeURIComponent(b.dataset.rm)}`, {method: 'DELETE'}); if (file === b.dataset.rm) file = null; await refresh(); }
      catch (err){ setMsg(err.message); }
    }));
    root.querySelectorAll('[data-pick]').forEach(tr => tr.addEventListener('click', async () => {
      file = tr.dataset.pick; chunks = null; renderDetail();
      try { chunks = (await api(`/kb/${sel}/chunks?source=${encodeURIComponent(file)}`)).chunks; } catch (e){ chunks = []; setMsg(e.message); }
      renderDetail();
    }));
    $('kbBack')?.addEventListener('click', () => { file = null; renderDetail(); });
    $('kbSearch')?.addEventListener('submit', async e => {
      e.preventDefault();
      const q = $('kbQ').value.trim(); if (!q) return;
      try { hits = (await api(`/search?collection=${encodeURIComponent(sel)}&k=5&q=${encodeURIComponent(q)}`)).results; } catch (err){ setMsg(err.message); hits = []; }
      renderDetail(); $('kbQ').value = q;
    });
  }

  const setMsg = t => { $('kbMsg').textContent = t; };
  async function refresh(){ await AA.loadCollections(); if (sel) { detail = await api(`/kb/${sel}/files`).catch(() => null); renderDetail(); } }

  async function upload(files){
    for (const f of files){
      setMsg(`Uploading ${f.name}…`);
      try { await api(`/kb/${sel}/files?name=${encodeURIComponent(f.name)}`, {method: 'POST', body: f}); setMsg(`${f.name} uploaded and indexed.`); }
      catch (e){ setMsg(`${f.name}: ${e.message}`); }
    }
    await refresh();
  }
  async function reindex(force){
    try { await api('/ingest', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({collection: sel, force})}); }
    catch (e){ setMsg(e.message); }
    await refresh();
  }

  $('kbNew').addEventListener('submit', async e => {
    e.preventDefault();
    const name = $('kbName').value.trim(); if (!name) return;
    try { const c = await api('/kb', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({name})});
      $('kbName').value = ''; setMsg(`Created "${c.name}". Add files on the right.`); await AA.loadCollections(); open(c.slug); }
    catch (err){ setMsg(err.message); }
  });
  $('kbList').addEventListener('click', e => { const b = e.target.closest('[data-col]'); if (b) open(b.dataset.col); });

  let paintT = null;
  const paintSoon = () => { if (paintT) return; paintT = setTimeout(() => { paintT = null; const l = $('kbLive'); if (l) l.textContent = liveLine(); if (detail) renderDetail(); }, 250); };
  AA.on(ev => {
    if (ev.node === 'ui' && (ev.state === 'collections' || ev.state === 'collection')){ renderList(); if (!sel && AA.collections.length) open(AA.collection); return; }
    if (!['ingest', 'source', 'extract', 'chunk', 'embed_docs', 'store'].includes(ev.node)) return;
    if (ev.node === 'ingest'){
      if (ev.state === 'start'){ live = ev.collection === sel ? {rid: ev.rid, running: true, files: {}} : null; }
      else if (live && ev.rid === live.rid){
        if (ev.state === 'plan') live.total = ev.files;
        if (ev.state === 'end'){ live.running = false; live.summary = ev; }
        if (ev.state === 'error'){ live.running = false; live.error = ev.error; }
      }
      paintSoon(); return;
    }
    if (!live || ev.rid !== live.rid || !ev.file) return;
    const f = live.files[ev.file] || (live.files[ev.file] = {at: 'extract'});
    live.cur = ev.file;
    if (ev.node === 'extract' && ev.state === 'skip') f.done = true;
    else if (ev.node !== 'source') f.at = ev.node;
    if (ev.node === 'store' && ev.state === 'end') f.done = true;
    paintSoon();
  });
})();
