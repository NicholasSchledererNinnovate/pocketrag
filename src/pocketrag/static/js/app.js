// The Pipeline page: one question followed through every stage, live from /events.
const $ = id => document.getElementById(id);
// Shared by the sidebar tabs (static/js/views/*.js): live events, settings, the chat's memory.
window.AA = {
  subs: new Set(), on(f){ this.subs.add(f); },
  emit(ev){ for (const f of this.subs){ try { f(ev); } catch (e){ console.error(e); } } },
  ctx: Object.assign({memory: true, budget: 8192, reserve: 512, strategy: 'oldest'}, JSON.parse(localStorage.getItem('aa.ctx') || '{}')),
  saveCtx(){ localStorage.setItem('aa.ctx', JSON.stringify(this.ctx)); this.emit({node: 'ui', state: 'ctx'}); },
  collection: localStorage.getItem('aa.kb') || null, // null: the server's default (the guide)
  collections: [],
  history: [],
};
const NS = 'http://www.w3.org/2000/svg';
const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt = ms => ms == null ? '' : ms < 1 ? '<1 ms' : ms >= 1000 ? (ms/1000).toFixed(1) + ' s' : Math.round(ms) + ' ms';
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;

// ---- model of the system --------------------------------------------------------
const NODES = {
  source:     {layer: 'indexing', cls: 'idx', title: 'Source',  sub: 'docs folder'},
  extract:    {layer: 'indexing', cls: 'idx', title: 'Extract', sub: 'plain text'},
  chunk:      {layer: 'indexing', cls: 'idx', title: 'Chunk',   sub: 'by heading'},
  embed_docs: {layer: 'indexing', cls: 'mdl', title: 'Embed',   sub: '768 numbers each'},
  store:      {layer: 'indexing', cls: 'idx', title: 'Vector table', sub: 'vectors · SQLite'},
  tokens:     {layer: 'indexing', cls: 'idx', title: 'Tokenise', sub: 'text → words'},
  fts:        {layer: 'indexing', cls: 'idx', title: 'Keyword index', sub: 'word → passages · FTS5'},
  client:   {layer: 'interface',  cls: 'app', title: 'Chat',           sub: 'you, or another user'},
  terms:    {layer: 'retrieval',  cls: 'idx', title: 'Pick the words', sub: 'keywords for BM25'},
  memory:   {layer: 'assembly',   cls: 'app', title: 'Earlier turns',  sub: 'this user\'s memory'},
  budget:   {layer: 'assembly',   cls: 'app', title: 'Window budget',  sub: 'what fits, what is cut'},
  queue:    {layer: 'generation', cls: 'app', title: 'Queue',          sub: 'wait for a model slot'},
  api:      {layer: 'interface',  cls: 'app', title: 'API',            sub: 'FastAPI · /ask /search'},
  embed:    {layer: 'retrieval',  cls: 'mdl', title: 'Embed query',    sub: 'nomic-embed-text · Ollama'},
  vector:   {layer: 'retrieval',  cls: 'idx', title: 'Vector search',  sub: 'cosine · SQLite'},
  keyword:  {layer: 'retrieval',  cls: 'idx', title: 'Keyword search', sub: 'BM25 · SQLite FTS5'},
  fusion:   {layer: 'retrieval',  cls: 'idx', title: 'Fusion',         sub: 'reciprocal rank · top k'},
  prompt:   {layer: 'assembly',   cls: 'app', title: 'Final prompt',   sub: 'instructions + passages + question'},
  tools:    {layer: 'generation', cls: 'app', title: 'Tools',          sub: 'tools the model may call'},
  generate: {layer: 'generation', cls: 'mdl', title: 'Generate',       sub: 'chat model · Ollama'},
  answer:   {layer: 'generation', cls: 'app', title: 'Answer',         sub: 'cited · streamed'},
};
// Each step and the steps that feed it. Edges are drawn between whatever boxes these map to.
const FEEDS = {extract: ['source'], chunk: ['extract'], embed_docs: ['chunk'], store: ['embed_docs'], tokens: ['chunk'], fts: ['tokens'],
  api: ['client'], embed: ['api'], terms: ['api'], vector: ['embed'], keyword: ['terms'],
  fusion: ['vector','keyword'], prompt: ['fusion', 'memory', 'budget'], queue: ['prompt'], tools: ['queue'], generate: ['tools', 'queue'], answer: ['generate']};

// ---- where each step runs --------------------------------------------------------
const LOC = {
  browser: 'Your browser', api: 'api container', ollama: 'Ollama', volume: 'index volume', docs: 'docs folder'};
const WHERE = {source: 'docs', files: 'docs', extract: 'api', chunk: 'api', embed_docs: 'ollama', vecstore: 'ollama', store: 'volume', tokens: 'api', fts: 'volume',
  client: 'browser', api: 'api', embed: 'ollama', vector: 'api', keyword: 'volume', retrieve: 'api', fusion: 'api',
  prompt: 'api', tools: 'api', generate: 'ollama', answer: 'api', terms: 'api', memory: 'browser', budget: 'api', queue: 'api'};
const locChip = id => WHERE[id] ? `<span class="loc l-${WHERE[id]}">${LOC[WHERE[id]]}</span>` : '';
// Which hops between machines/containers each step uses (see the Infrastructure layer).
const HOPS_OF = {client: ['br-ts', 'ts-api'], api: ['ts-api'], embed: ['api-oll'], embed_docs: ['api-oll'], generate: ['api-oll'],
  keyword: ['api-vol'], store: ['api-vol'], fts: ['api-vol'], source: ['docs-api'], extract: ['docs-api']};

// ---- switches: turn parts of the pipeline off to see what each contributes -------
const SWITCHES = {
  vector:       {label: 'Vector search', off: 'Only keyword search runs; the question is never embedded.'},
  keyword:      {label: 'Keyword search', off: 'Only vector search runs; exact names and rare words are easier to miss.'},
  context:      {label: 'Passages in the prompt', off: 'The model gets the question alone and answers from memory (or says it doesn\'t know).'},
  instructions: {label: 'Instructions (system prompt)', off: 'No rule to stay in the passages or cite them: watch the citations disappear.'},
  generate:     {label: 'Language model', off: 'Retrieval runs, but nothing is written: you get the sources only.'},
  stream:       {label: 'Streaming', off: 'The answer arrives in one piece at the end, so the wait feels much longer.'},
  tools:        {label: 'Tools', off: 'The model can only answer from the passages: no calculator, clock, weather, reminders, calendar or your own tools.'},
};
const sw = Object.assign(Object.fromEntries(Object.keys(SWITCHES).map(k => [k, true])), JSON.parse(localStorage.getItem('aa.switches') || '{}'));
const SW_OF = {vector: ['vector'], keyword: ['keyword'], retrieve: ['vector', 'keyword'], prompt: ['context', 'instructions'],
  generate: ['generate'], api: ['stream'], tools: ['tools']};
// ---- which kind of search (retrieval) this RAG uses ---------------------------------
const RAG = {
  keyword: {short: 'Keyword search', name: 'Keyword search', tag: 'sparse · BM25',
    stores: 'An inverted index: every word, and the passages it appears in (SQLite FTS5).',
    finds: 'Passages that share the question\'s exact words. Rare words count more than common ones.',
    good: 'Exact names: function and parameter names, error messages, IDs.',
    misses: 'Other wording for the same idea: "blocked by the browser" never matches "CORS".',
    cost: 'No model call. A lookup in the index, about a millisecond.',
    tryq: 'What does response_model_exclude_unset do?', guideq: 'What does cancel_event do?'},
  dense: {short: 'Vector search', name: 'Vector search', tag: 'dense · embeddings',
    stores: 'One list of 768 numbers per passage, made by an embedding model (nomic-embed-text).',
    finds: 'Passages whose meaning is closest to the question\'s, by cosine similarity, whatever words they use.',
    good: 'Questions in plain language, and paraphrases.',
    misses: 'Exact rare names can blur into similar-looking ones.',
    cost: 'The question must be embedded first: one call to Ollama.',
    tryq: 'My React app on localhost:3000 gets blocked by the browser when it calls my API. How do I allow it?',
    guideq: 'How does it decide which search results to trust when the two searches disagree?'},
  hybrid: {short: 'Hybrid search', name: 'Hybrid', tag: 'both · fused by rank',
    stores: 'Both indexes, built from the same chunks.',
    finds: 'Runs both searches (30 candidates each) and merges the lists with reciprocal rank fusion.',
    good: 'Both kinds of question. The usual default for RAG.',
    misses: 'A passage only one search finds can be pushed down by passages both find.',
    cost: 'An embedding call plus both searches.',
    tryq: 'How do I read a cookie in FastAPI?', guideq: 'Explain the fusion step'},
};
const ragMode = () => sw.vector && sw.keyword ? 'hybrid' : sw.vector ? 'dense' : sw.keyword ? 'keyword' : 'none';
const UNUSED = id => (['embed_docs', 'store'].includes(id) && !sw.vector) || (['tokens', 'fts'].includes(id) && !sw.keyword);
let cmp = null, cmpBusy = false;
function setRag(m){
  sw.vector = m !== 'keyword'; sw.keyword = m !== 'dense';
  localStorage.setItem('aa.switches', JSON.stringify(sw)); renderAll(); swSummary();
}
function renderRag(){
  const sec = $('ragtype'), m = ragMode();
  if (!sec) return;
  const row = (k, l) => `<tr><th>${l}</th>${['keyword', 'dense', 'hybrid'].map(x => `<td class="${x === m ? 'sel' : ''}">${esc(RAG[x][k])}</td>`).join('')}</tr>`;
  sec.innerHTML = `<h2>Which kind of RAG: how passages are found</h2>
    <div class="ragbar"><div class="seg" role="radiogroup" aria-label="Search type">
      ${['keyword', 'dense', 'hybrid'].map(x => `<button type="button" role="radio" aria-checked="${x === m}" data-rag="${x}">${RAG[x].name}<small>${RAG[x].tag}</small></button>`).join('')}
    </div><p class="note">${m === 'none' ? 'Both searches are switched off, so nothing is retrieved and the model answers from memory.' :
      `Now using <b>${RAG[m].name}</b>. Both indexes are always built, so switching needs no re-indexing: only the search changes. The next question uses it.`}</p></div>
    <table class="ragtbl"><thead><tr><th></th>${['keyword', 'dense', 'hybrid'].map(x => `<th class="${x === m ? 'sel' : ''}">${RAG[x].name}<br><small>${RAG[x].tag}</small></th>`).join('')}</tr></thead>
      <tbody>${row('stores', 'What it stores')}${row('finds', 'How it finds passages')}${row('good', 'Good at')}${row('misses', 'Misses')}${row('cost', 'Cost per question')}</tbody></table>
    <div class="cmpbox"><div class="cmphead"><b>Compare all three on one question</b>
      <span class="note">Same question, three searches, top 5 each. Hover a passage to find it in the other lists.</span></div>
      <form class="cmpform" id="cmpForm"><input id="cmpQ" placeholder="Type a question" value="${esc(cmp?.query || '')}">
        <button type="submit" class="pbtn go" ${cmpBusy ? 'disabled' : ''}>${cmpBusy ? 'Searching…' : 'Compare'}</button></form>
      <div class="cmptry">${['keyword', 'dense'].map(x => { const q = AA.collection === 'pocketrag-guide' ? RAG[x].guideq : RAG[x].tryq;
        return `<button type="button" class="pbtn" data-cmpq="${esc(q)}">Try: ${esc(q.length > 48 ? q.slice(0, 46) + '…' : q)}</button>`; }).join('')}</div>
      ${cmp?.keyword ? cmpHTML(cmp) : ''}
      <p class="note">Other kinds of RAG change what happens around this step, not the search itself: rewriting the question first (HyDE, multi-query), re-ranking with a second model, graph RAG over linked entities, or agentic RAG, where the model decides when to search (see Tools (MCP)).</p></div>`;
  sec.querySelector('#cmpForm').onsubmit = e => { e.preventDefault(); runCompare($('cmpQ').value.trim()); };
}
AA.renderRag = renderRag;
function cmpHTML(c){
  const how = {keyword: `<div class="how">question → words: ${c.terms.map(t => `<code${STOP.has(t) ? ' class="stop" title="A common word: searched, but worth almost nothing"' : ''}>${esc(t)}</code>`).join(' ')}</div>`,
    dense: `<div class="how">question → ${c.vector.dims} numbers (${c.ms.embed} ms to embed, ${c.ms.dense} ms to search): <code>[${c.vector.head.slice(0, 4).join(', ')}, …]</code></div>`,
    hybrid: `<div class="how">both lists (${c.candidates} each), merged by 1 / (60 + rank)</div>`};
  const ms = {keyword: `${c.ms.keyword} ms`, dense: `${(c.ms.embed + c.ms.dense).toFixed(1)} ms`, hybrid: `${(c.ms.embed + c.ms.dense + c.ms.keyword).toFixed(1)} ms`};
  const other = (r, x) => x === 'keyword' ? (r.dense_rank ? `vector #${r.dense_rank}` : `not in vector top ${c.candidates}`)
    : x === 'dense' ? (r.keyword_rank ? `keyword #${r.keyword_rank}` : `not in keyword top ${c.candidates}`)
    : `keyword ${r.keyword_rank ? '#' + r.keyword_rank : '–'} · vector ${r.dense_rank ? '#' + r.dense_rank : '–'}`;
  const col = x => `<div class="cmpcol ${x === ragMode() ? 'sel' : ''}"><h4><span>${RAG[x].name}</span><span class="mono">${ms[x]}</span></h4>${how[x]}
    <ol>${c[x].map(r => { const path = String(r.section || r.source).split(' > '), last = path.pop();
      return `<li data-cid="${esc(r.id)}" title="${esc(r.section)}">${path.length ? `<span class="path">${esc(path.at(-1))} ›</span>` : ''}<b>${esc(last)}</b>
      <span class="mono">${esc(r.source)} · ${other(r, x)}</span>
      ${r.matched.length ? `<span class="words">words in it: ${r.matched.map(t => `<code>${esc(t)}</code>`).join(' ')}</span>` : '<span class="words">none of the question\'s words</span>'}</li>`; }).join('') || '<li class="muted">Nothing found.</li>'}</ol></div>`;
  return `<div class="cmpgrid">${col('keyword')}${col('dense')}${col('hybrid')}</div>`;
}
async function runCompare(q){
  if (!q || cmpBusy) return;
  cmpBusy = true; cmp = {...(cmp || {}), query: q}; renderRag();
  try {
    const r = await fetch('/compare?' + new URLSearchParams({q, k: 5, collection: AA.collection}));
    if (!r.ok) throw new Error((await r.json()).detail || r.statusText);
    cmp = await r.json();
  } catch (err){ cmp = null; alert('Compare failed: ' + err.message); }
  cmpBusy = false; renderRag(); requestAnimationFrame(layoutWires);
}
document.addEventListener('click', e => {
  const b = e.target.closest?.('[data-rag]'); if (b) setRag(b.dataset.rag);
  const t = e.target.closest?.('[data-cmpq]'); if (t){ $('cmpQ').value = t.dataset.cmpq; runCompare(t.dataset.cmpq); }
});
document.addEventListener('mouseover', e => {
  const li = e.target.closest?.('.cmpcol li[data-cid]');
  document.querySelectorAll('.cmpcol li.hl').forEach(x => x.classList.remove('hl'));
  if (li) document.querySelectorAll(`.cmpcol li[data-cid="${CSS.escape(li.dataset.cid)}"]`).forEach(x => x.classList.add('hl'));
});

function isOff(id){
  if (id === 'embed') return !sw.vector;
  if (id === 'terms') return !sw.keyword;
  if (id === 'fusion') return !(sw.vector && sw.keyword);
  if (id === 'answer') return !sw.generate;
  if (id === 'retrieve') return !sw.vector && !sw.keyword;
  return (SW_OF[id] || []).length === 1 && !sw[SW_OF[id][0]];
}

// ---- what each step is for --------------------------------------------------------
const INFO = {
  source: {def: 'The documents the system is allowed to answer from.', job: 'Lists every Markdown, text or PDF file under the docs folder, which the api container reads through a read-only mount.',
    see: 'Add a file to the folder and press Index changes: only that file goes through the rest of the pipeline.', code: 'loaders.py · iter_documents()'},
  extract: {def: 'Turning a file into plain text.', job: 'Reads Markdown as text and pulls the text layer out of PDFs, so every later step works on the same kind of input.',
    see: 'Expand Indexing to see the raw text of the file being read.', code: 'loaders.py · _read_pdf()'},
  chunk: {def: 'Splitting a document into passages of a few hundred words.', job: 'Search returns passages, not whole files. Each chunk stays under one heading and keeps the heading path, so it still makes sense on its own.',
    see: 'Smaller chunks give sharper matches but less context per passage. The chunk list shows the heading path carried with each one.', code: 'chunking.py · chunk_document()'},
  embed_docs: {def: 'An embedding: a list of 768 numbers that captures what a passage means.', job: 'Sends each chunk to the embedding model in Ollama, a separate model server outside the API (switch on Show where it runs to see where).',
    see: 'This is the slow part of indexing: watch the Embed box time each file.', code: 'embeddings.py · OllamaEmbedder.embed_documents()'},
  store: {def: 'The vector table: each passage\'s 768 numbers, ready to compare with a question\'s.', job: 'Writes each chunk\'s vector into a SQLite table, in one file on a Docker volume that survives restarts. Vector search reads it.',
    see: 'Switch the search type to Keyword search: this lane is still built, but nothing reads it.', code: 'store.py · VectorStore.replace_document()'},
  tokens: {def: 'Tokenising: splitting text into the words a keyword index looks up.', job: 'SQLite FTS5 lower-cases the text, splits it on spaces and punctuation, and trims word endings (Porter stemming), so "Cookies" and "cookie" are the same term. No model is involved.',
    see: 'In the Search types tab\'s comparison, the keyword column shows which of the question\'s words each passage contains.', code: 'store.py · chunks_fts (SQLite FTS5)'},
  fts: {def: 'An inverted index: for every word, the list of passages it appears in, and how often.', job: 'Keyword search (BM25) reads it: a passage scores higher when it contains more of the question\'s words, and rare words count more. Built in the same SQLite file as the vectors.',
    see: 'Ask for an exact name like response_model_exclude_unset in Keyword search, then in Vector search.', code: 'store.py · VectorStore.keyword_search()'},
  client: {def: 'Whoever asks: this page, curl, or another program.', job: 'Sends the question over HTTP and reads the answer back as a stream of events.',
    see: 'Switch on Show where it runs to see which machines and containers the request crosses.', code: 'static/js/app.js · ask()'},
  api: {def: 'The web server that runs the pipeline.', job: 'FastAPI in a Docker container. It checks the request, runs retrieval, builds the prompt, calls the model and streams the answer back as Server-Sent Events.',
    see: 'Switch streaming off to feel the difference: the same answer, but nothing until the end.', code: 'api/answers.py · ask()'},
  embed: {def: 'Turning the question into the same kind of 768 numbers as the passages.', job: 'Makes the question comparable with every passage by meaning, not wording. Runs in Ollama, reached over HTTP from the API.',
    see: 'Switch vector search off and this step is skipped entirely.', code: 'embeddings.py · embed_query()'},
  vector: {def: 'Vector search: finding passages whose numbers point the same way as the question\'s (cosine similarity).', job: 'Catches passages that mean the same thing in different words, like "allow my frontend" and "CORS".',
    see: 'Switch it off and ask about something phrased differently from the docs: the right passage often drops out.', code: 'store.py · dense_search()'},
  keyword: {def: 'Keyword search (BM25): ranking passages by how often, and how rarely, the question\'s words appear.', job: 'Catches exact names, like a function or parameter, that meaning-based search can blur.',
    see: 'Switch it off and ask about an exact name such as BackgroundTasks: compare the hits.', code: 'store.py · keyword_search()'},
  fusion: {def: 'Reciprocal rank fusion: combining two ranked lists by summing 1 / (60 + rank).', job: 'Passages near the top of both lists win, without having to compare cosine scores with BM25 scores directly.',
    see: 'With either search off there is only one list, so fusion just passes it through.', code: 'retrieval.py · reciprocal_rank_fusion()'},
  terms: {def: 'The question\'s words, as keyword search uses them.', job: 'The question is lower-cased and split into words; each word becomes a term in an OR query, like "cookie" OR "read". No model is involved, so this takes microseconds.',
    see: 'Open row 5 to see the words and the exact query; the Search types tab compares keyword, vector and hybrid search on one question.', code: 'store.py · fts_query()'},
  memory: {def: 'Earlier turns: what this user asked and was answered before.', job: 'With memory on, the chat sends the user\'s earlier questions and answers with the new one, so "can I make it optional?" knows what "it" is. Each user in the chat has their own.',
    see: 'Ask a follow-up with memory on, then with it off.', code: 'api/answers.py · /ask history'},
  budget: {def: 'The window budget: making sure the prompt fits in the model\'s context window.', job: 'Estimates each part of the prompt in tokens, keeps room for the answer, and cuts the oldest turns or the lowest passages when it doesn\'t fit.',
    see: 'Set the window to 1k in Context window and ask three follow-ups.', code: 'context.py · fit_context()'},
  queue: {def: 'The queue: a line in front of the model.', job: 'The model can only write a few answers at once (its slots). Other questions wait here, first in, first out, and are turned away if the line is full.',
    see: 'In Load and queue, send six users at once with two slots.', code: 'modelqueue.py · ModelQueue.slot()'},
  tools: {def: 'Tools: functions the model can ask the app to run, like a calculator or a clock.', job: 'The model is shown each ticked tool\'s name, description and inputs. If it asks for one, the app runs it and adds the result to the conversation, then the model writes its answer. These are the same tools as the Tools tab, called directly instead of through an MCP server.',
    see: 'Ask "What is 37 × 91, and what time is it in Tokyo?" and watch this step light up. Untick a tool in the Tools tab and ask again.', code: 'tools.py · call_rounds()'},
  prompt: {def: 'The text the model actually reads.', job: 'A fixed instruction (answer only from the passages, cite them), the numbered passages, then the question.',
    see: 'Switch the passages off: the model answers from memory or says it doesn\'t know. Switch the instructions off: the citations disappear.', code: 'pipeline.py · build_messages()'},
  generate: {def: 'The language model writing the answer, one token (word piece) at a time.', job: 'The chat model in Ollama predicts each next token from the prompt and what it has written so far.',
    see: 'Expand Generation to see each token\'s confidence and the passages it draws on.', code: 'llm.py · OllamaChat.stream_detailed()'},
  answer: {def: 'The finished reply, with [n] citations pointing at passages.', job: 'Streamed back to the client token by token; the citations are checked against the passages that were really sent.',
    see: 'Click a citation in the chat to trace that passage back through every step.', code: 'pipeline.py · cited_indices()'},
};
INFO.files = INFO.source; INFO.vecstore = INFO.embed_docs; INFO.retrieve = {def: 'Retrieval: finding the passages most likely to answer the question.', job: 'Runs two different searches, by meaning and by keyword, and keeps 30 candidates from each.',
  see: 'Use the two switches to run either search alone and compare what comes back.', code: 'retrieval.py · Retriever.search()'};
const openInfo = new Set(JSON.parse(localStorage.getItem('aa.info') || '[]'));
function aboutHTML(id){
  const a = INFO[id]; if (!a) return '';
  const sws = (SW_OF[id] || []).map(k => `<div class="swrow">${swBtn(k)}<div><b>${SWITCHES[k].label}</b> · ${sw[k] ? 'on' : 'off'}<br><span class="muted">${sw[k] ? 'Off: ' : 'Now: '}${SWITCHES[k].off}</span></div></div>`).join('');
  return `<div class="about">
    <div><h5>Definition</h5><p>${a.def}</p></div>
    <div><h5>Its job here</h5><p>${a.job}</p></div>
    <div><h5>What you can observe</h5><p>${a.see}</p></div>
    <p class="code">${a.code} ${locChip(id)}</p>${sws}
    <button type="button" class="pbtn askstep" data-askstep="${esc(({files: 'Source', vecstore: 'Embed', retrieve: 'retrieval'})[id] || NODES[id]?.title || id)}">Ask the guide about this step</button></div>`;
}
const swBtn = k => `<button type="button" class="sw" role="switch" aria-checked="${sw[k]}" data-sw="${k}" aria-label="${SWITCHES[k].label}" title="${SWITCHES[k].label}: ${sw[k] ? 'on' : 'off'}"></button>`;

// Some server events become steps of their own on the grid.
function gridEvents(ev){
  const {node, state} = ev;
  if (node === 'keyword' && state === 'start') return [{...ev, node: 'terms'}, {...ev, node: 'terms', state: 'end', ms: 0}, ev];
  if (node === 'keyword' && state === 'skip') return [{...ev, node: 'terms'}, ev];
  if (node === 'context' && state === 'plan'){
    const out = [{...ev, node: 'budget', state: 'start'}, {...ev, node: 'budget', state: 'end'}];
    const turns = (ev.parts || []).filter(p => p.kind === 'history' && !p.dropped).length;
    if (turns) out.unshift({rid: ev.rid, t: ev.t, node: 'memory', state: 'start'}, {rid: ev.rid, t: ev.t, node: 'memory', state: 'end', turns});
    return out;
  }
  if (node === 'queue'){
    if (state === 'wait') return [{...ev, state: 'start'}];
    if (state === 'admit') return [{...ev, state: 'end', ms: ev.waited_ms}];
    if (state === 'reject') return [{...ev, state: 'error'}];
    return [];
  }
  return [ev];
}

// ---- the stage grid: one row per stage, side by side = the same phase ------------
const openRows = new Set(JSON.parse(localStorage.getItem('aa.rows') || '[8, 11]'));
let showLoc = localStorage.getItem('aa.loc') === '1';
let idxFolded = localStorage.getItem('aa.idxfold') === '1';
const saveRows = () => localStorage.setItem('aa.rows', JSON.stringify([...openRows]));
// The detail views ask "is this part open?": each answers from the rows.
const expanded = {
  get infra(){ return showLoc; }, get indexing(){ return false; }, get interface(){ return openRows.has(4); },
  get retrieval(){ return openRows.has(6); }, get assembly(){ return openRows.has(8); }, get generation(){ return openRows.has(11); }};
const ROWS = [
  {n: 1, phase: 'index', name: 'Collect', sub: 'which files', cells: [[], ['source'], []], tab: ['kb', 'Knowledge base'], open: ['files']},
  {n: 2, phase: 'index', name: 'Prepare', sub: 'text, then passages', cells: [[], ['extract', 'chunk'], []], open: ['chunk']},
  {n: 3, phase: 'index', name: 'Index', sub: 'both lanes at once', cells: [['embed_docs', 'store'], [], ['tokens', 'fts']], lane: true, open: ['vecstore', 'ftsinfo']},
  {n: 4, phase: 'ask', name: 'Ask', sub: 'who, and what came before', cells: [[], ['client', 'api'], []], tab: ['', 'Chat panel →'], open: ['client', 'api']},
  {n: 5, phase: 'ask', name: 'Encode', sub: 'question → search input', cells: [['embed'], [], ['terms']], lane: true, rag: true, tab: ['rag', 'Compare search types'], open: ['embed', 'terms', 'fuse']},
  {n: 6, phase: 'ask', name: 'Search', sub: '30 candidates each', cells: [['vector'], [], ['keyword']], lane: true, open: ['retrieve']},
  {n: 7, phase: 'ask', name: 'Rank', sub: 'hybrid only', cells: [[], ['fusion'], []], open: ['fusion']},
  {n: 8, phase: 'ask', name: 'Assemble', sub: 'fit it in the window', cells: [['memory'], ['prompt'], ['budget']], tab: ['context', 'Context window'], open: ['prompt', 'budget']},
  {n: 9, phase: 'ask', name: 'Wait', sub: 'for a model slot', cells: [[], ['queue'], []], tab: ['load', 'Load and queue'], open: ['queue']},
  {n: 10, phase: 'ask', name: 'Act', sub: 'optional', cells: [[], ['tools'], []], tab: ['mcp', 'Tools'], open: ['tools']},
  {n: 11, phase: 'ask', name: 'Write', sub: 'token by token', cells: [[], ['generate'], []], open: ['gen', 'attn']},
  {n: 12, phase: 'ask', name: 'Deliver', sub: 'back to the chat', cells: [[], ['answer'], []], open: ['answer']},
];
const boxOf = n => n === 'context' ? 'budget' : n;
function rowOpenHTML(r){
  const card = (cls, title, sub, body) => `<div class="node stage ${cls}"><div class="t"><span>${title}</span></div><div class="s">${sub}</div><div class="detail">${body}</div></div>`;
  const parts = r.open.map(k => {
    if (k === 'fuse') return card('idx rowwide fusepanel', 'Hybrid · two lists become one', 'reciprocal rank fusion: each list adds 1 / (60 + rank), the sums decide the order', `<div data-detail="fuse">${detail('fuse')}</div>`);
    if (k === 'gen') return `<div class="rowwide genview"><div class="node stage app ctxpanel"><div class="t"><span>Context the model can draw on</span></div>
         <div class="s">live: which passage each part of the answer uses</div><div class="detail" data-detail="ctx">${detail('ctx')}</div></div>${stage('generate', 0)}</div>`;
    if (k === 'attn') return `<div class="rowwide node stage mdl attnpanel" id="attnBox"></div>`;
    if (k === 'ftsinfo') return card('idx', '3b · Keyword index', 'words → passages · SQLite FTS5',
      `<p>Built from the same chunks in the same pass. FTS5 lower-cases each passage, splits it into words and trims their endings (Porter stemming), then records which passages contain each word and how often.</p><p class="muted">Keyword search reads it with BM25: more of the question's words, and rarer words, score higher. No model is involved.</p>`);
    if (k === 'budget') return card('app rowwide', 'Window budget', 'what fits in the context window, and what was cut', `<div id="ctxMini"><p class="muted">Ask a question to see how much of the window it filled.</p></div><p><a href="#/context">Open Context window</a> to change the window size and what gets cut.</p>`);
    if (k === 'queue') return card('app', 'Queue', 'first in, first out, in front of the model', `<div data-detail="queue">${detail('queue')}</div>`);
    return k === 'prompt' ? `<div class="rowwide">${stage(k, 0)}</div>` : stage(k, 0);
  }).join('');
  return `<div class="sdetail" data-row-detail="${r.n}">${parts}</div>`;
}
function renderGrid(){
  const g = $('sgrid'); if (!g) return;
  const m = ragMode(), fadeD = !sw.vector, fadeS = !sw.keyword;
  let i = 0;
  const cell = (ids, lane, r) => `<div class="cell ${lane}${r.lane ? ' lanecell' : ''}${r.lane && ids.length > 1 ? ' stack' : ''}${r.lane && ((lane === 'dense' && fadeD) || (lane === 'sparse' && fadeS)) ? ' faded' : ''}">${ids.map(id => nodeHTML(id, i++, 'g')).join('')}</div>`;
  const link = r => r.tab ? (r.tab[0] ? `<a href="#/${r.tab[0]}">${r.tab[1]} →</a>` : `<span>${r.tab[1]}</span>`) : '';
  const tab = r => (r.rag
    ? `<div class="seg mini" role="radiogroup" aria-label="Search type">${['keyword', 'dense', 'hybrid'].map(x => `<button type="button" role="radio" aria-checked="${x === m}" data-rag="${x}">${{keyword: 'Keyword', dense: 'Vector', hybrid: 'Hybrid'}[x]}</button>`).join('')}</div>`
    : '') + link(r);
  const row = r => `<div class="srow${openRows.has(r.n) ? ' open' : ''}" data-row="${r.n}"${r.phase === 'index' ? ' data-layer="indexing"' : ''}>
      <div class="gutc"><button type="button" class="sg" data-rowtog="${r.n}" aria-expanded="${openRows.has(r.n)}"><b>${r.n} · ${r.name}</b><small>${r.sub}</small>${chevron}</button><div class="stab">${tab(r)}</div></div>
      ${cell(r.cells[0], 'dense', r)}${cell(r.cells[1], 'shared', r)}${cell(r.cells[2], 'sparse', r)}</div>
    ${openRows.has(r.n) ? rowOpenHTML(r) : ''}`;
  g.innerHTML = `<div class="shead"><span></span><span class="dense">dense lane · meaning</span><span>shared</span><span class="sparse">sparse lane · exact words</span></div>
    <div class="phase"><button type="button" class="phead" data-fold aria-expanded="${!idxFolded}">Before any question · indexing${chevron}</button>
      <span class="idxbar"><button type="button" class="pbtn go" data-ingest="0">Index changes</button>
      <button type="button" class="pbtn" data-ingest="1">Rebuild all</button><span class="msg" id="idxmsg">${idxLine()}</span></span></div>
    ${idxFolded ? '' : ROWS.filter(r => r.phase === 'index').map(row).join('')}
    <div class="phase"><span class="phead">Each question</span><span class="msg">${m === 'none' ? 'no search is switched on' : 'searching with ' + RAG[m].name}</span></div>
    ${ROWS.filter(r => r.phase === 'ask').map(row).join('')}`;
  g.querySelectorAll('[data-ingest]').forEach(b => { b.disabled = !!idx.running; b.onclick = () => runIngest(b.dataset.ingest === '1'); });
  dia.classList.toggle('showloc', showLoc); $('locTog').checked = showLoc;
  const ip = $('infraPanel'); ip.hidden = !showLoc;
  if (showLoc) ip.innerHTML = `<div class="lhead"><span class="ltitle">Infrastructure: where each part runs</span></div>${infraHTML()}`;
  if ($('ragtype')) renderRag();
  window.ctxRenderMini?.();
  attnMount();
  drawVector();
}
document.addEventListener('click', e => {
  // clicking a step on the grid opens its row
  const nb = e.target.closest?.('.sgrid .node.g');
  if (nb && !e.target.closest('button, a, input')){ const n = +nb.closest('.srow').dataset.row; if (!openRows.has(n)){ openRows.add(n); saveRows(); renderAll(); } return; }
  const t = e.target.closest?.('[data-rowtog]');
  if (t){ const n = +t.dataset.rowtog; openRows.has(n) ? openRows.delete(n) : openRows.add(n); saveRows(); renderAll(); return; }
  if (e.target.closest?.('[data-fold]')){ idxFolded = !idxFolded; localStorage.setItem('aa.idxfold', idxFolded ? '1' : '0'); renderAll(); }
});
document.addEventListener('change', e => {
  if (e.target.id !== 'locTog') return;
  showLoc = e.target.checked; localStorage.setItem('aa.loc', showLoc ? '1' : '0'); renderAll();
});

// ---- latest request's data, for the expanded views -------------------------------
let data = {};          // node -> merged payloads of the latest request
let genText = '';
let currentRid = null;
const dataByRid = new Map(), genByRid = new Map(), logByRid = new Map();
let selected = null;    // {rid, id, n}: a cited passage being traced
let idx = {files: new Map()};  // latest indexing run
const newGen = () => ({toks: [], links: [], passages: [], sel: null, pinned: false, recent: []});
let gen = newGen();
const genStateByRid = new Map();

// ---- rendering a layer -----------------------------------------------------------
const chevron = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M2 3.5 5 6.5 8 3.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>';

function nodeHTML(id, i, extraCls = '', title, sub, body = ''){
  const n = NODES[id] || {};
  const own = (SW_OF[id] || []).length === 1 ? swBtn(SW_OF[id][0]) : '';
  const info = INFO[id] ? `<button type="button" class="ibtn" data-info="${id}" aria-expanded="${openInfo.has(id)}" aria-label="About ${esc(n.title || id)}" title="What is this?">i</button>` : '';
  const unused = UNUSED(id);
  const cls = [n.cls || '', extraCls, isOff(id) || unused ? 'off' : '', openInfo.has(id) ? 'withinfo' : ''].join(' ');
  if (unused) sub = `built, not searched in ${RAG[ragMode()]?.short || 'this mode'}`;
  const attr = extraCls.includes('stage') ? 'data-stage' : 'data-box';
  return `<div class="node ${cls}" ${attr}="${id}" data-loc="${WHERE[id] || ''}" style="--i:${i}">
    <div class="t"><span>${esc(title || n.title)}</span><span class="acts"><span class="ms mono"></span>${own}${info}</span></div>
    <div class="s">${esc(sub || n.sub)}</div>${extraCls.includes('stage') ? '' : `<div class="locrow">${locChip(id)}</div>`}
    ${openInfo.has(id) ? aboutHTML(id) : ''}${body}</div>`;
}
document.addEventListener('click', e => {
  const b = e.target.closest?.('[data-info]');
  if (b){ const id = b.dataset.info; openInfo.has(id) ? openInfo.delete(id) : openInfo.add(id);
    localStorage.setItem('aa.info', JSON.stringify([...openInfo])); renderAll(); return; }
  const s2 = e.target.closest?.('[data-sw]');
  if (s2){ const k = s2.dataset.sw; sw[k] = !sw[k]; localStorage.setItem('aa.switches', JSON.stringify(sw)); renderAll(); swSummary(); }
});
function swSummary(){
  // the search switches are the search type, already named above the rows: no banner for them
  const off = Object.keys(SWITCHES).filter(k => !sw[k] && k !== 'vector' && k !== 'keyword');
  $('swsum').innerHTML = off.length ? `Switched off: ${off.map(k => SWITCHES[k].label).join(', ')} · <button type="button" id="swreset">turn all back on</button>` : '';
  $('swreset')?.addEventListener('click', () => { Object.keys(sw).forEach(k => { if (k !== 'vector' && k !== 'keyword') sw[k] = true; }); localStorage.setItem('aa.switches', JSON.stringify(sw)); renderAll(); swSummary(); });
}

const STAGES = {
  files:    {cls: 'idx', title: '1 · Read files',     sub: 'source → plain text'},
  chunk:    {cls: 'idx', title: '2 · Chunk',          sub: 'split by heading, ~220 words'},
  vecstore: {cls: 'mdl', title: '3 · Embed and store',sub: 'chunks → vectors → SQLite'},
  client:   {cls: 'app', title: 'Client',      sub: 'where the request comes from'},
  api:      {cls: 'app', title: 'API',         sub: 'FastAPI · routes and streams'},
  embed:    {cls: 'mdl', title: '1 · Embed',   sub: 'question → 768 numbers · vector lane'},
  terms:    {cls: 'idx', title: 'Pick the words', sub: 'question → keyword query · keyword lane'},
  retrieve: {cls: 'idx', title: '2 · Retrieve',sub: 'two searches, 30 candidates each'},
  fusion:   {cls: 'idx', title: '3 · Rerank',  sub: 'fuse the lists · build the prompt'},
  prompt:   {cls: 'app', title: '4 · Final prompt', sub: 'exactly what the model reads · colour = where each part came from'},
  tools:    {cls: 'app', title: 'Tools · before the answer', sub: 'the model may ask for a tool; the app runs it and adds the result to the prompt'},
  generate: {cls: 'mdl', title: 'Generate · token by token', sub: 'each piece, its confidence and its sources'},
  answer:   {cls: 'app', title: 'Answer',      sub: 'streamed back with citations'},
};
function stage(id, i){
  const s = STAGES[id];
  const sws = (SW_OF[id] || []).length > 1 ? `<div class="swrow" style="display:flex;gap:14px;flex-wrap:wrap">${SW_OF[id].map(k => `<label style="display:flex;gap:6px;align-items:center;font-size:12px">${swBtn(k)}${SWITCHES[k].label}</label>`).join('')}</div>` : '';
  const offNote = (id === 'embed' || id === 'terms') && isOff(id) ? `<p class="offline">Switched off: ${id === 'embed' ? 'vector' : 'keyword'} search doesn't run, so this step is skipped.</p>` : '';
  return nodeHTML(id, i, 'stage ' + s.cls, s.title.replace(/^\d+ · /, ''), s.sub, `<div class="locrow">${locChip(id)}</div>${offNote}${sws}<div class="detail" data-detail="${id}">${detail(id)}</div>`);
}

let topo = null;
const shortModel = m => String(m || '').replace(/^ollama:/, '').replace(/-q\d.*$/, '').replace(/-instruct.*$/, '');
const LOCAL = h => ['localhost', '127.0.0.1', '[::1]', '::1', ''].includes(h);
// What the server reports (/topology) decides the labels: no machine is assumed.
function where(){
  const t = topo || {api: {}, ollama: {}, store: {}, docs: {}};
  const here = LOCAL(location.hostname), server = here ? 'this computer' : location.hostname;
  const oh = t.ollama.host || '', docker = !!t.api.in_container;
  const ollamaAt = oh === 'host.docker.internal' ? `on ${server}, outside Docker` : LOCAL(oh) ? (docker ? 'in the container\'s network' : `on ${server}`) : oh ? `on ${oh}` : '';
  return {t, here, server, oh, docker, ollamaAt};
}
function applyTopology(){
  const w = where(), m = shortModel(w.t.ollama.chat_model);
  if (m) NODES.generate.sub = `${m} · Ollama`;
  LOC.api = w.docker ? 'api container' : 'api process';
  HOP_NAME.ts = w.here ? 'local port' : 'network';
  Object.assign(HOP_DEF, {
    'br-ts': ['browser', 'ts', w.here ? 'HTTP on this computer' : 'HTTP over the network',
      w.here ? 'Browser and server are the same machine, so nothing leaves it.' : `Between two machines: your browser and ${w.server}.`],
    'ts-api': ['ts', 'api', w.docker ? 'Docker port forward' : 'local socket', w.docker ? 'From the host into the container.' : 'Straight into the API process.'],
    'api-oll': ['api', 'oll', `HTTP to ${w.oh || 'Ollama'}${w.t.ollama.port ? ':' + w.t.ollama.port : ''}`,
      w.oh === 'host.docker.internal' ? 'Leaves the container: the models run in Ollama outside Docker, where they can use the GPU. Each embedding and each answer crosses here.'
        : 'Each embedding and each answer is an HTTP call to Ollama.'],
    'api-vol': ['api', 'vol', 'SQLite file reads and writes', 'Same process, different storage: the index is one SQLite file' + (w.docker ? ' on a volume, so it survives the container being rebuilt.' : '.')],
    'docs-api': ['docs', 'api', 'read-only file reads', 'The documents stay where they are; the API can read them but not change them.'],
  });
}
function infraHTML(){
  const {t, here, server, docker, ollamaAt} = where();
  const box = (id, loc, title, lines, cls = '') => `<div class="ibox ${cls} ${loc ? 'l-' + loc : ''}" id="inf-${id}" data-loc="${loc || ''}"><b>${title}</b>${lines.filter(Boolean).map(l => `<small>${l}</small>`).join('')}<span class="cnt" id="cnt-${id}"></span></div>`;
  return `<div class="infra">
    ${box('browser', 'browser', 'Your browser', [here ? 'on the same computer as the server' : 'on your own device', esc(location.origin)])}
    <div class="ibox host" id="inf-runner"><b>${esc(server)}</b><small>the server, as your browser reaches it</small>
      <div class="irow">
        ${box('ts', '', here ? 'local port' : 'network', [`:${esc(location.port || (location.protocol === 'https:' ? '443' : '80'))} → the API`, here ? 'loopback only' : 'reached from your device'])}
        ${box('oll', 'ollama', 'Ollama', [esc(ollamaAt || 'model server'), `:${t.ollama.port || 11434} · ${esc(shortModel(t.ollama.chat_model) || 'chat model')}`, esc(shortModel(t.ollama.embedder) || 'embedding model')])}
      </div>
      <div class="ibox vm" id="inf-vm"><b>${docker ? 'Docker' : 'Python'}</b><small>${docker ? 'the API runs in a Linux container' : 'the API runs directly on this machine'}</small>
        <div class="vmgrid">
          ${box('api', 'api', docker ? 'api container' : 'api process', [`host ${esc(t.api.host || '…')}`, `FastAPI · Python ${esc(t.api.python || '…')}`, docker ? 'port 8000 published by Docker' : (t.api.pid ? `pid ${t.api.pid}` : '')])}
          ${box('vol', 'volume', 'index', [esc(t.store.path || '…'), `${t.store.chunks ?? '…'} chunks · SQLite`])}
          ${box('docs', 'docs', 'docs folder', [esc(t.docs.path || '…') + ' · read-only', docker ? 'mounted into the container' : 'a folder on this machine'])}
        </div></div></div></div>
    <ul class="hoplist">${Object.entries(HOP_DEF).map(([id, [a, b, label, why]]) => `<li id="hl-${id}" class="${hopOn.get(id) ? 'on' : ''}"><i></i><span><b>${HOP_NAME[a]} → ${HOP_NAME[b]}</b> · ${label}<span class="hc mono">${hopCount[id] ? ` · ${hopCount[id]}×` : ''}</span><br><span class="muted">${why}</span></span></li>`).join('')}</ul>`;
}
const HOP_NAME = {browser: 'Your browser', ts: 'network', api: 'api', oll: 'Ollama', vol: 'index', docs: 'docs folder'};
const HOP_DEF = {
  'br-ts': ['browser', 'ts', 'HTTP', ''], 'ts-api': ['ts', 'api', 'port forward', ''], 'api-oll': ['api', 'oll', 'HTTP to Ollama', ''],
  'api-vol': ['api', 'vol', 'SQLite file reads and writes', ''], 'docs-api': ['docs', 'api', 'read-only file reads', ''],
};
const hopCount = {}, hopOn = new Map();
function drawInfra(){
  const g = $('infra'); if (!g) return; g.innerHTML = '';
  if (!expanded.infra) return;
  for (const [id, [a, b, label]] of Object.entries(HOP_DEF)){
    const A = $('inf-' + a), B = $('inf-' + b); if (!A || !B) continue;
    const ra = rectOf(A), rb = rectOf(B);
    const ca = [ra.x + ra.w / 2, ra.y + ra.h / 2], cb = [rb.x + rb.w / 2, rb.y + rb.h / 2];
    let x1, y1, x2, y2;
    if (Math.abs(ca[0] - cb[0]) > Math.abs(ca[1] - cb[1]) * 1.2){ // side by side
      const r = cb[0] > ca[0]; x1 = r ? ra.x + ra.w : ra.x; x2 = r ? rb.x : rb.x + rb.w; y1 = ca[1]; y2 = cb[1];
    } else { const d = cb[1] > ca[1]; x1 = ca[0]; x2 = cb[0]; y1 = d ? ra.y + ra.h : ra.y; y2 = d ? rb.y : rb.y + rb.h; }
    const horiz = Math.abs(x2 - x1) > Math.abs(y2 - y1), m = horiz ? (x1 + x2) / 2 : (y1 + y2) / 2;
    const d = horiz ? `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}` : `M${x1},${y1} C${x1},${m} ${x2},${m} ${x2},${y2}`;
    const p = document.createElementNS(NS, 'path'); p.setAttribute('d', d); p.setAttribute('class', 'hop' + (hopOn.get(id) ? ' on' : '')); p.id = 'hop-' + id; g.appendChild(p);
    const li = $('hl-' + id);
    if (li){ li.classList.toggle('on', !!hopOn.get(id)); const c = li.querySelector('.hc'); if (c) c.textContent = hopCount[id] ? ` · ${hopCount[id]}×` : ''; }
  }
}
function lightInfra(ev){
  const loc = WHERE[ev.node], hops = HOPS_OF[ev.node] || [];
  if (ev.state === 'start'){
    if (loc) document.querySelector(`.ibox[data-loc="${loc}"]`)?.classList.add('on');
    hops.forEach(h => { hopOn.set(h, (hopOn.get(h) || 0) + 1); hopCount[h] = (hopCount[h] || 0) + 1; });
    if (hops.length) drawInfra();
  } else if (ev.state === 'end' || ev.state === 'error'){
    hops.forEach(h => hopOn.set(h, Math.max(0, (hopOn.get(h) || 1) - 1)));
    if (hops.length) setTimeout(drawInfra, 260);
    if (loc) setTimeout(() => {
      const busy = [...requests.values()].some(r => [...r.active].some(n => WHERE[n] === loc));
      if (!busy) document.querySelector(`.ibox[data-loc="${loc}"]`)?.classList.remove('on');
    }, 260);
  }
}
async function loadTopology(){
  try { topo = await fetch('/topology').then(r => r.json()); applyTopology(); renderGrid(); requestAnimationFrame(layoutWires); } catch {}
}

function renderAll(){
  renderGrid();
  requestAnimationFrame(() => { layoutWires(); paint(); });
  document.fonts?.ready.then(layoutWires);
}

function refreshDetail(id){
  const el = document.querySelector(`[data-detail="${id}"]`);
  if (!el) return;
  el.innerHTML = detail(id);
  el.classList.remove('fresh'); void el.offsetWidth; el.classList.add('fresh');
  if (id === 'embed') drawVector();
  requestAnimationFrame(layoutWires);
}

// ---- what each expanded step shows ----------------------------------------------
const wait = t => `<p class="wait">${t}</p>`;
function hitsList(top, cls){
  if (!top?.length) return '<p class="muted">No matches.</p>';
  const max = Math.max(...top.map(h => Math.abs(h.score))) || 1;
  const sid = selected?.rid === currentRid ? selected.id : null;
  return `<ol class="hits">` + top.map((h, i) => `<li class="${h.id === sid ? 'sel' : ''}">
      <span class="r">${i + 1}</span><span class="sec" title="${esc(h.section)}">${esc(h.section || h.source)}</span><span class="sc">${h.score.toFixed(3)}</span>
      <span class="src">${esc(h.source)}</span>
      <span class="bar"><i style="width:${Math.max(4, Math.abs(h.score) / max * 100)}%;animation-delay:${i * 24}ms"></i></span></li>`).join('') + `</ol>`;
}

// ---- the final prompt, split by where each part came from --------------------------
function promptSegments(messages){
  const segs = [];
  const HEAD = /^\[(\d+)\] source: (.*?) \| section: (.*)$/gm;
  for (const m of messages){
    if (m.role === 'system'){ segs.push({kind: 'sys', role: 'system', text: m.content}); continue; }
    if (m.role === 'tool'){ segs.push({kind: 'tool', role: 'tool', name: m.tool_name, text: m.content}); continue; }
    const c = m.content, heads = [...c.matchAll(HEAD)];
    const qi = c.lastIndexOf('\n\nQuestion: ');
    if (!heads.length){
      if (qi >= 0){ segs.push({kind: 'glue', role: m.role, text: c.slice(0, qi + 12)}); segs.push({kind: 'q', text: c.slice(qi + 12)}); }
      else segs.push({kind: 'q', role: m.role, text: c});
      continue;
    }
    segs.push({kind: 'glue', role: m.role, text: c.slice(0, heads[0].index)});
    heads.forEach((h, i) => {
      const end = i + 1 < heads.length ? heads[i + 1].index : (qi >= 0 ? qi : c.length);
      segs.push({kind: 'p', n: +h[1], source: h[2], section: h[3], text: c.slice(h.index, end)});
    });
    if (qi >= 0){ segs.push({kind: 'glue', text: c.slice(qi, qi + 12)}); segs.push({kind: 'q', text: c.slice(qi + 12)}); }
  }
  return segs;
}
const segCls = sg => sg.kind === 'p' ? 'pp' + (((sg.n - 1) % 8) + 1) : {sys: 'psys', q: 'pq', glue: 'pglue', tool: 'ptool'}[sg.kind];
function finalPrompt(){
  const p = data.prompt;
  if (data.prompt?.skipped) return skipNote(data.prompt.skipped);
  if (!p?.messages) return wait(data.fusion ? 'Building…' : 'Built once the passages are ranked: instructions, then the top passages, then your question.');
  const segs = promptSegments(p.messages);
  const total = segs.reduce((a, sg) => a + sg.text.length, 0) || 1;
  const parts = new Map();
  segs.forEach(sg => { const k = segCls(sg); const e = parts.get(k) || {cls: k, sg, chars: 0}; e.chars += sg.text.length; parts.set(k, e); });
  const label = e => e.sg.kind === 'tool' ? 'Tool results' : e.sg.kind === 'sys' ? 'Instructions (system prompt)' : e.sg.kind === 'q' ? 'Your question' : e.sg.kind === 'glue' ? 'Glue text (labels)' : `[${e.sg.n}] ${e.sg.section || e.sg.source}`;
  const selN = selected?.rid === currentRid ? selected.n : null;
  const text = segs.map((sg, i) => `<span class="seg ${segCls(sg)}${sg.kind === 'p' && sg.n === selN ? ' sel' : ''}" data-seg="${i}"${sg.n ? ` data-pn="${sg.n}"` : ''}>${sg.role && sg.kind !== 'glue' ? `<span class="role">${esc(sg.role)}</span>` : ''}${sg.kind === 'glue' && sg.role ? `<span class="role">${esc(sg.role)}</span>` : ''}${esc(sg.text.replace(/^\n+|\n+$/g, ''))}</span>`).join('');
  fpSegs = segs;
  return `<p class="muted">The model never sees the searches, the scores or the documents: only this text, ${promptTokens(data)} (${p.chars.toLocaleString()} characters). It is shown raw, exactly as sent, Markdown included. Hover any part to see where it came from.</p>
    <div class="fpwrap"><div class="fptext">${text}</div>
      <div class="fpside">
        <div><h4>Make-up</h4><div class="fpbar">${[...parts.values()].map(e => `<i class="${e.cls}" style="flex:${e.chars}" title="${esc(label(e))}"></i>`).join('')}</div></div>
        <ul class="fplegend">${[...parts.values()].map(e => `<li class="${e.cls}" data-legend="${e.cls}"${e.sg.n ? ` data-pn="${e.sg.n}"` : ''}><i></i><span>${esc(label(e))}</span><span>${Math.round(e.chars / total * 100)}%</span></li>`).join('')}</ul>
        <div class="fpinfo" id="fpinfo"><p class="muted">Hover the prompt or the legend.</p></div>
      </div></div>`;
}
let fpSegs = [];
// One estimate everywhere: the Window budget's (about 4 characters per token). Tools add their
// instructions and results after budgeting, so that extra is named rather than folded in.
function promptTokens(d){
  const used = d.budget?.used, est = d.prompt?.approx_tokens;
  if (used == null) return est != null ? `~${est.toLocaleString()} tokens (estimated)` : '~… tokens';
  const extra = (est ?? used) - used;
  return `~${used.toLocaleString()} tokens (estimated, as in Window budget)` + (extra > 10 && (d.toolsLog || []).length ? `, plus ~${extra.toLocaleString()} for the tool instructions and results added after it` : '');
}
function segInfo(sg){
  const d = data, cls = segCls(sg);
  if (sg.kind === 'tool'){
    const call = (d.toolsLog || []).find(x => x.state === 'call' && x.name === sg.name);
    return `<h6 class="${cls}"><i></i>Tool result: ${esc(sg.name || '')}</h6><p>The model asked for this tool before answering. The app ran it and added what it returned to the conversation as a "tool" message, so the answer can use it.</p>
      <dl><dt>Called with</dt><dd><code>${esc(JSON.stringify(call?.args || {}))}</code></dd><dt>From</dt><dd><code>tools.py · call_rounds()</code>, the same tools as the Tools tab</dd></dl>`;
  }
  if (sg.kind === 'sys') return `<h6 class="${cls}"><i></i>Instructions</h6><p>A fixed system prompt, the same for every question: answer only from the passages, cite them as [n], and say "I don't know" otherwise.</p>
    <dl><dt>From</dt><dd><code>pipeline.py · SYSTEM_PROMPT</code></dd><dt>Effect</dt><dd>Switch it off on this node and the citations disappear.</dd></dl>`;
  if (sg.kind === 'q'){
    const terms = queryTerms(d.keyword?.query).filter(t => !STOP.has(t)).join(', ');
    return `<h6 class="${cls}"><i></i>Your question</h6><p>Typed in the chat and placed last, so it's the freshest thing the model reads before answering.</p>
      <dl><dt>From</dt><dd>the chat box → <code>/ask</code></dd>${d.embed?.dims ? `<dt>Also</dt><dd>embedded into ${d.embed.dims} numbers for vector search</dd>` : ''}${terms ? `<dt>Keywords</dt><dd>${esc(terms)}</dd>` : ''}</dl>`;
  }
  if (sg.kind === 'glue') return `<h6 class="${cls}"><i></i>Glue text</h6><p>Labels the code adds so the model can tell the parts apart: "Context:", the [n] source | section headers' framing, and "Question:".</p><dl><dt>From</dt><dd><code>pipeline.py · build_messages()</code></dd></dl>`;
  const f = d.fusion?.final?.[sg.n - 1] || {}, vh = d.vector?.top?.find(h => h.id === f.id), kh = d.keyword?.top?.find(h => h.id === f.id);
  const gp = gen.passages.find(x => x.n === sg.n);
  const used = gp ? [gp.cites ? `cited ${gp.cites}×` : '', gp.copied ? `${gp.copied} copied phrases` : ''].filter(Boolean).join(', ') : '';
  return `<h6 class="${cls}"><i></i>Passage [${sg.n}]</h6><p>${esc(sg.section || '')}</p>
    <dl><dt>File</dt><dd>${esc(sg.source)}</dd>${f.id ? `<dt>Chunk</dt><dd>${esc(f.id)}</dd>` : ''}
      <dt>Vector</dt><dd>${f.vector_rank ? '#' + f.vector_rank + (vh ? ` · cosine ${vh.score.toFixed(3)}` : '') : 'not found'}</dd>
      <dt>Keyword</dt><dd>${f.keyword_rank ? '#' + f.keyword_rank + (kh ? ` · BM25 ${kh.score.toFixed(2)}` : '') : 'not found'}</dd>
      ${f.score != null ? `<dt>Fusion</dt><dd>${f.score.toFixed(4)} → position ${sg.n}</dd>` : ''}
      <dt>Size</dt><dd>${sg.text.split(/\s+/).length} words</dd>
      ${gen.toks.length ? `<dt>Answer</dt><dd>${used || 'not visibly used'}</dd>` : ''}</dl>`;
}
function hoverSeg(sg, on){
  document.querySelectorAll('.hov').forEach(e => e.classList.remove('hov'));
  if (!on || !sg) return;
  const cls = segCls(sg);
  document.querySelectorAll(sg.n ? `[data-pn="${sg.n}"]` : `.seg.${cls}, .fplegend li.${cls}`).forEach(e => { if (!e.matches('.seg') || e.matches('.' + cls)) e.classList.add('hov'); });
  const info = $('fpinfo'); if (info) info.innerHTML = segInfo(sg);
}
document.addEventListener('mouseover', e => {
  const s1 = e.target.closest?.('.seg'), lg = e.target.closest?.('.fplegend li');
  if (s1) hoverSeg(fpSegs[+s1.dataset.seg], true);
  else if (lg) hoverSeg(fpSegs.find(sg => segCls(sg) === lg.dataset.legend), true);
});
document.addEventListener('mouseout', e => { if (e.target.closest?.('.fptext, .fplegend') && !e.relatedTarget?.closest?.('.fptext, .fplegend')) hoverSeg(null, false); });

const skipNote = r => `<p class="skipnote">Switched off for this question: ${esc(r)}.</p>`;
// Common English words. Keyword search still sends them (BM25 gives them almost no weight);
// the lab only dims them, so the words that matter stand out.
const STOP = new Set(('a an and are as at be but by can do does did for from has have how i if in into is it its me my no not of on or ' +
  'so than that the their them then there these they this to too was we were what when where which who why will with would you your').split(' '));
const queryTerms = q => (q || '').match(/"([^"]+)"/g)?.map(t => t.slice(1, -1)) || [];
const termsHTML = (terms, stems = {}) => `<div class="terms">${terms.map(t => STOP.has(t)
  ? `<span class="stop" title="A common word: searched, but worth almost nothing">${esc(t)}</span>`
  : `<span>${esc(t)}${stems?.[t] && stems[t] !== t ? `<small> → ${esc(stems[t])}</small>` : ''}</span>`).join('')}</div>`;
function detail(id){
  const d = data;
  const own = {embed: 'embed', fusion: 'fusion', prompt: 'prompt', generate: 'generate', answer: 'answer'}[id];
  if (own && d[own]?.skipped) return id === 'embed' && isOff('embed') ? '' : skipNote(d[own].skipped); // the panel already says it is off
  switch (id){
  case 'files': {
    if (!idx.folder) return wait('Press Index changes to watch the documents folder being read.');
    const list = [...idx.files].slice(-40).map(([f, x]) => `<li class="${x.status === 'indexed' ? 'added' : ''}"><span>${esc(f)}</span><span>${x.status === 'indexed' ? x.chunks + ' chunks' : esc(x.status)}</span></li>`).join('');
    const e = idx.extract;
    return `<p class="muted">Reading <code>${esc(idx.folder)}</code>. Files whose text hasn't changed since the last run are skipped.</p>
      <ul class="files">${list}</ul>
      ${e ? `<div><h4>Plain text of ${esc(e.file)}</h4><p class="muted">${e.chars.toLocaleString()} characters · ${e.words.toLocaleString()} words</p><pre class="raw">${esc(e.preview)}…</pre></div>` : ''}`;
  }
  case 'chunk': {
    const c = idx.chunk;
    if (!c) return wait(idx.running ? 'Waiting for a changed file…' : 'Chunks of the file being indexed appear here.');
    return `<p class="muted">Split <b>${esc(c.file)}</b> into <b>${c.n}</b> chunks of up to ${c.size} words, overlapping ${c.overlap}, never crossing a heading.</p>
      <ol class="chunks">${c.chunks.map(k => `<li><div class="h">${esc(k.heading || '(no heading)')}</div><div class="m">${esc(k.id)} · ${k.words} words</div><div class="x">${(AA.mdLite || esc)(k.text)}</div></li>`).join('')}</ol>
      ${c.n > c.chunks.length ? `<p class="muted">… and ${c.n - c.chunks.length} more.</p>` : ''}
      <p class="muted">Each chunk keeps its heading path, so a passage that says "use it like this" still says what "it" is.</p>`;
  }
  case 'vecstore': {
    const e = idx.embed, st = idx.store, sum = idx.summary;
    if (!e && !sum) return wait('Vectors for each chunk appear here.');
    const max = e ? Math.max(...e.sample.map(Math.abs)) || 1 : 1;
    return `${e ? `<p class="muted">Embedded <b>${e.n}</b> chunks of ${esc(e.file)} with <b>${esc(e.model.replace(/^ollama:/, ''))}</b> in ${fmt(e.ms)}, ${e.dims} numbers each.</p>
      <div><h4>First 24 numbers of chunk 1</h4><div class="strip">${e.sample.map(x => `<i style="background:${heat(x, max)}"></i>`).join('')}</div></div>` : ''}
      ${st ? `<p class="muted">Wrote ${st.rows} rows: the text into the keyword index (FTS5), the vectors into SQLite, in ${fmt(st.ms)}.</p>` : ''}
      ${sum ? `<dl class="kv"><dt>Indexed</dt><dd>${sum.added} files · ${sum.chunks} chunks</dd><dt>Skipped</dt><dd>${sum.unchanged} unchanged</dd><dt>Removed</dt><dd>${sum.removed}</dd><dt>Index</dt><dd>${sum.total} chunks</dd><dt>Took</dt><dd>${fmt(sum.ms)}</dd></dl>` : ''}`;
  }
  case 'client':
    return d.embed?.text ? `<div><h4>Question</h4><div class="qtext">${esc(d.embed.text)}</div></div>
      <dl class="kv"><dt>Path</dt><dd>${esc(d.client?.path || '')}</dd><dt>Total</dt><dd>${fmt(d.client?.ms) || 'in flight'}</dd></dl>`
      : wait('Waiting for a question.');
  case 'api':
    return d.api ? `<dl class="kv"><dt>Route</dt><dd>POST ${esc(d.api.path || '')}</dd>
      <dt>Status</dt><dd>${d.api.status ?? 'streaming'}</dd><dt>Time</dt><dd>${fmt(d.api.ms) || 'in flight'}</dd></dl>
      <p class="muted">Validates the request, runs retrieval, then streams the answer as Server-Sent Events.</p>` : wait('Waiting for a request.');

  case 'embed': {
    const e = d.embed;
    if (!e) return wait('Ask a question to see it turned into numbers.');
    if (!e.vector) return `<div><h4>Question</h4><div class="qtext">${esc(e.text)}</div></div>${wait('Embedding…')}`;
    const v = e.vector, head = v.slice(0, 6).map(x => x.toFixed(3)).join(', ');
    return `<div><h4>Question</h4><div class="qtext">${esc(e.text)}</div></div>
      <ol class="steps"><li>Sent to <b>${esc(e.model.replace(/^ollama:/, ''))}</b> in Ollama</li>
        <li>Returned <b>${e.dims}</b> numbers in <b>${fmt(e.ms)}</b></li>
        <li>Scaled to length <b>${e.norm.toFixed(3)}</b> so only direction counts</li></ol>
      <div><h4>The vector</h4><canvas class="vec" id="vec" width="32" height="${Math.ceil(v.length / 32)}" aria-label="Heatmap of the ${e.dims} vector values"></canvas>
        <div class="legend"><span>negative</span><span>one square per dimension</span><span>positive</span></div></div>
      <p class="nums">[${head}, … ${v.length - 6} more]</p>
      <p class="muted">Questions with similar meaning get similar vectors, so the next step compares numbers, not words.</p>`;
  }
  case 'terms': {
    const k = d.keyword;
    if (k?.skipped) return isOff('terms') ? '' : skipNote(k.skipped);
    if (!k?.query && !k?.text) return wait('Ask a question to see it split into the words keyword search looks up.');
    const terms = queryTerms(k.query), stems = k.stems || {};
    const words = (k.text || '').toLowerCase().match(/[a-z0-9_]+/g) || [];
    const changed = terms.filter(t => stems[t] && stems[t] !== t);
    return `${k.text ? `<div><h4>Question</h4><div class="qtext">${esc(k.text)}</div></div>` : ''}
      <ol class="steps"><li>Lower-cased and split into <b>${words.length || terms.length}</b> words; one-letter words and repeats are dropped</li>
        <li>Each word becomes a <b>term</b>; ${changed.length ? `the index trims endings (Porter stemming), so ${changed.slice(0, 3).map(t => `<code>${esc(t)}</code> → <code>${esc(stems[t])}</code>`).join(', ')}` : 'the index trims word endings (Porter stemming), so "cookies" also matches "cookie"'}</li>
        <li>The terms are joined into one <b>OR</b> query for SQLite FTS5, in <b>${fmt(k.ms) || '…'}</b></li></ol>
      <div><h4>The words</h4>${termsHTML(terms, stems)}
        <div class="legend"><span>dimmed: a common word, searched but worth almost nothing</span></div></div>
      <div><h4>The query sent to FTS5</h4><pre class="raw">${esc(k.query)}</pre></div>
      <p class="muted">How BM25 scores: each query word a passage contains adds to its score, more when the word is rare across all
        passages and when it appears often in a short passage. Common words are in nearly every passage, so they add almost nothing.</p>`;
  }
  case 'fuse': {
    const m = ragMode();
    if (m === 'none') return '<p class="skipnote">Both searches are switched off, so nothing is retrieved and there is nothing to fuse.</p>';
    if (m !== 'hybrid') return `<p class="skipnote">Only ${RAG[m].name.toLowerCase()} is on, so fusion just passes its list through: its order is the final order.</p>`;
    const f = d.fusion;
    if (f?.skipped) return skipNote(f.skipped);
    if (!f?.final) return wait('Once both searches return, their two rankings are combined here, passage by passage.');
    const c = f.c, part = r => r ? 1 / (c + r) : 0, top = Math.max(...f.final.map(r => r.score)) || 1;
    const rows = f.final.map((r, i) => { const v = part(r.vector_rank), k = part(r.keyword_rank);
      return `<tr><td>${i + 1}</td><td title="${esc(r.source)} · ${esc(r.section)}">${esc(r.section || r.source)}</td>
        <td class="ln dn">${r.vector_rank ? `#${r.vector_rank} <span>${v.toFixed(4)}</span>` : '<span>–</span>'}</td>
        <td class="ln sp">${r.keyword_rank ? `#${r.keyword_rank} <span>${k.toFixed(4)}</span>` : '<span>–</span>'}</td>
        <td class="sum"><span class="fbar"><i class="dn" style="width:${(v / top * 100).toFixed(1)}%"></i><i class="sp" style="width:${(k / top * 100).toFixed(1)}%"></i></span>${r.score.toFixed(4)}</td></tr>`; }).join('');
    return `<table class="fusetbl"><thead><tr><th>#</th><th>Passage</th><th class="ln dn">Vector rank · 1/(${c}+r)</th><th class="ln sp">Keyword rank · 1/(${c}+r)</th><th>Sum</th></tr></thead><tbody>${rows}</tbody></table>
      <p class="muted">Blue comes from the vector list, amber from the keyword list. A passage both searches found gets two shares, so it usually beats one that only one search found, even at rank #1. The top ${f.k} go into the prompt in this order.</p>`;
  }
  case 'retrieve': {
    const v = d.vector, k = d.keyword;
    if (!v && !k) return wait('Searches run once the question is embedded.');
    if (v?.skipped && k?.skipped) return skipNote(v.skipped);
    const terms = queryTerms(k?.query);
    return `<div><h4>Vector search · cosine</h4>
        ${v?.skipped ? skipNote(v.skipped) : v ? `<p class="muted">Compared with all ${v.scanned} passages; kept the ${v.candidates} closest.</p>${hitsList(v.top)}` : wait('Searching…')}</div>
      <div><h4>Keyword search · BM25</h4>
        ${k?.skipped ? skipNote(k.skipped) : k ? `${termsHTML(terms, k.stems)}
          <p class="muted">Ranked passages by how often and how rarely these words appear; kept ${k.candidates}.</p>${hitsList(k.top)}` : wait('Searching…')}</div>`;
  }
  case 'fusion': {
    const f = d.fusion, p = d.prompt;
    if (!f) return wait('Fuses both lists once the searches finish.');
    const rows = f.final.map((r, i) => {
      const rv = r.vector_rank, rk = r.keyword_rank;
      const sel = selected?.rid === currentRid && selected.id === r.id ? 'sel' : '';
      return `<tr class="${sel} pp${i + 1}" data-pn="${i + 1}"><td>${i + 1}</td><td title="${esc(r.source)} · ${esc(r.section)}">${esc(r.section || r.source)}</td>
        <td class="${rv ? 'hi' : ''}">${rv ?? '–'}</td><td class="${rk ? 'hi' : ''}">${rk ?? '–'}</td><td>${r.score.toFixed(4)}</td></tr>`;
    }).join('');
    return `<div><h4>Fusion</h4><p class="formula">score = Σ 1 / (${f.c} + rank)</p>
        <table class="rrf"><thead><tr><th>#</th><th>Passage</th><th>Vec</th><th>Key</th><th>Score</th></tr></thead><tbody>${rows}</tbody></table>
        <p class="muted">Passages high in both lists win. The top ${f.k} go into the final prompt, in this order, as [1] to [${f.k}].</p></div>`;
  }
  case 'prompt': return finalPrompt();
  case 'queue': {
    const q = d.queue;
    if (!q) return wait('Each question waits here for one of the model\'s slots. With several users asking at once, some wait longer.');
    return `<dl class="kv"><dt>Place in line</dt><dd>${q.position ?? '…'}</dd><dt>Slots in use</dt><dd>${q.active ?? '…'} of ${q.slots ?? '…'}</dd>
      <dt>Waited</dt><dd>${q.waited_ms != null ? fmt(q.waited_ms) : 'waiting…'}</dd></dl>
      <p class="muted">Retrieval runs straight away; only the model is shared. <a href="#/load">Load and queue</a> sends many users at once and changes the number of slots.</p>`;
  }
  case 'tools': {
    if (!sw.tools) return skipNote('Tools are switched off, so the model answers from the passages alone.');
    const log = d.toolsLog || [];
    if (!log.length) return wait(chatTools().length
      ? `Offered on the next question: ${chatTools().join(', ')}. Change which ones in the Tools tab.`
      : 'No tools are ticked in the Tools tab.');
    const offered = log[0].offered || [];
    const rows = log.filter(x => x.state !== 'start').map(x =>
      x.state === 'decide' ? `<li><span class="mono">round ${x.round} · ${fmt(x.ms)}</span> ${x.wants.length ? `the model asks for <b>${x.wants.map(esc).join(', ')}</b>` : 'the model starts answering in words: no tool needed'}</li>`
      : x.state === 'call' ? `<li><span class="mono">call</span> <code>${esc(x.name)}(${esc(JSON.stringify(x.args))})</code></li>`
      : x.state === 'result' ? `<li class="${x.error ? 'err' : ''}"><span class="mono">result · ${fmt(x.took)}</span> <code>${esc(x.result.length > 300 ? x.result.slice(0, 300) + '…' : x.result)}</code></li>`
      : x.state === 'end' ? `<li><span class="mono">done · ${fmt(x.ms)}</span> ${x.calls ? `${x.calls} tool ${x.calls === 1 ? 'call' : 'calls'}, added to the prompt as "tool" messages` : 'no tool calls'}</li>` : '').join('');
    return `<p class="muted">Offered: ${offered.map(n => `<code>${esc(n)}</code>`).join(' ') || 'none'}. The model sees each tool's name, description and input schema. It either asks for tools or starts its answer.</p>
      <ol class="toollog">${rows}</ol>`;
  }
  case 'ctx': {
    if (!gen.passages.length) return wait(d.prompt ? 'Waiting for the model…' : 'Waiting for retrieval.');
    return `<p class="muted">${promptTokens(d)}: a fixed instruction, these passages, then the question.</p>
      <div class="ctxsort" role="group" aria-label="Order of the sources">${ctxSortHTML()}</div>
      <ol class="ctxlist">${ctxListHTML()}</ol>
      <p class="muted">The bar compares how close in meaning the sentence just written is to each passage (longest = closest).</p>`;
  }
  case 'generate': {
    const g = d.generate;
    if (!g) return wait('Waiting for the prompt.');
    const tps = g.ms && g.pieces ? (g.pieces / (g.ms / 1000)).toFixed(1) : null;
    if (!expanded.generation) return `<dl class="kv"><dt>First token</dt><dd>${fmt(g.first_ms) || '…'}</dd>
      <dt>Tokens</dt><dd>${g.pieces ?? '…'}${tps ? ' · ' + tps + '/s' : ''}</dd></dl><div class="stream" id="stream">${esc(genText)}</div>`;
    return `<dl class="kv"><dt>First token</dt><dd>${fmt(g.first_ms) || '…'}</dd><dt>Tokens</dt><dd id="tokcount">${g.pieces ?? gen.toks.length}${tps ? ' · ' + tps + '/s' : ''}</dd></dl>
      <div class="keyrow"><span style="--kc:var(--app)">cites [n]</span><span style="--kc:var(--idx)">copies words from</span><span style="--kc:var(--mdl)">closest in meaning</span><span>shaded = model was less sure</span></div>
      <div class="toks" id="toks">${gen.toks.map(tokHTML).join('')}</div>
      <div id="tokinfo">${tokInfo()}</div>`;
  }
  case 'answer':
    return d.answer ? `<dl class="kv"><dt>Tokens</dt><dd>${d.answer.pieces}</dd><dt>Total</dt><dd>${fmt(d.client?.ms) || '…'}</dd></dl>
      <p class="muted">Streamed to the client token by token; [n] markers point at the passages.</p>` : wait('Waiting for the model.');
  }
  return '';
}

function heat(x, max){
  const a = Math.min(1, Math.abs(x) / max) ** 0.7, col = x >= 0 ? [220, 154, 108] : [125, 155, 224], paper = [246, 244, 239];
  return `rgb(${col.map((ch, j) => Math.round(paper[j] + (ch - paper[j]) * a))})`;
}
function idxLine(){
  if (idx.running){
    const done = [...idx.files.values()].filter(f => f.status === 'indexed' || f.status === 'unchanged').length;
    return `Indexing ${done}${idx.total ? ' of ' + idx.total : ''} files${idx.cur ? ' · now ' + idx.cur : ''}…`;
  }
  if (idx.error) return 'Indexing failed: ' + idx.error;
  if (idx.summary && !idx.summary.added && !idx.summary.removed) return `Nothing changed: all ${idx.summary.unchanged} files are already indexed (${idx.summary.total} chunks). Press Rebuild all to watch every step.`;
  if (idx.summary) return `Last run: ${idx.summary.added} files re-indexed, ${idx.summary.unchanged} unchanged · ${idx.summary.total} chunks`;
  return 'Not run from this page yet';
}
async function runIngest(force){
  idx.running = true; renderGrid();
  try {
    const r = await fetch('/ingest', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({force})});
    if (!r.ok){ idx.error = r.status === 409 ? 'already running' : (await r.json().catch(() => ({}))).detail || 'error ' + r.status; idx.running = false; renderGrid(); }
  } catch { idx.error = 'server unreachable'; idx.running = false; renderGrid(); }
}
let idxTimer = null;
function idxRefresh(){
  if (idxTimer) return;
  idxTimer = setTimeout(() => {
    idxTimer = null;
    ['files', 'chunk', 'vecstore'].forEach(id => { const el = document.querySelector(`[data-detail="${id}"]`); if (el){ el.innerHTML = detail(id); } });
    const m = $('idxmsg'); if (m) m.textContent = idxLine();
    requestAnimationFrame(layoutWires);
  }, 250);
}
function idxSteady(on){ // the whole indexing pipeline glows while a run is in progress, instead of flashing per file
  dia.querySelectorAll('[data-layer="indexing"] .node').forEach(n => n.classList.toggle('active', on));
  ['docs', 'ollama', 'volume'].forEach(l => document.querySelector(`.ibox[data-loc="${l}"]`)?.classList.toggle('on', on));
  for (const h of ['docs-api', 'api-oll', 'api-vol']) hopOn.set(h, on ? 1 : 0);
  drawInfra();
}
function onIndexEvent(ev){
  const f = ev.file, file = f && (idx.files.get(f) || idx.files.set(f, {status: 'reading'}).get(f));
  if (f) idx.cur = f;
  if (ev.node === 'ingest'){
    if (ev.state === 'plan'){ idx.total = ev.files; idxRefresh(); return; }
    if (ev.state === 'start') idx = {files: new Map(), running: true, folder: ev.folder};
    else if (ev.state === 'end') Object.assign(idx, {running: false, summary: ev});
    else Object.assign(idx, {running: false, error: ev.error});
    renderGrid(); requestAnimationFrame(layoutWires);
    idxSteady(idx.running);
    return;
  }
  if (ev.state === 'skip') file.status = 'unchanged';
  else if (ev.state === 'end'){
    if (ev.node === 'extract'){ idx.extract = ev; file.status = 'chunking'; idx.chunk = idx.embed = idx.store = null; }
    if (ev.node === 'chunk'){ idx.chunk = ev; file.chunks = ev.n; file.status = 'embedding'; }
    if (ev.node === 'embed_docs'){ idx.embed = ev; file.status = 'storing'; }
    if (ev.node === 'store'){ idx.store = ev; file.status = 'indexed'; }
  }
  idxRefresh();
}

// Sources can be listed by how much the answer used them, or in retrieval order, either way round.
let ctxOrder = localStorage.getItem('aa.ctxorder') || 'use', ctxRev = localStorage.getItem('aa.ctxrev') === '1';
const useScore = p => 3 * p.cites + 2 * p.copied + (p.meant || 0);
function ctxRanked(){
  const r = [...gen.passages].sort((a, b) => ctxOrder === 'use' ? useScore(b) - useScore(a) || a.n - b.n : a.n - b.n);
  return ctxRev ? r.reverse() : r;
}
const ctxListHTML = () => ctxRanked().map((p, k) => ctxItem(p, k)).join('');
const ctxSortHTML = () => `<div class="seg mini" role="radiogroup">${[['use', 'Most used'], ['retrieval', 'Retrieval rank']].map(([k, l]) =>
  `<button type="button" role="radio" aria-checked="${ctxOrder === k}" data-ctxorder="${k}">${l}</button>`).join('')}</div>
  <button type="button" class="pbtn rev" data-ctxrev title="Reverse the order">${ctxRev ? 'Least first ↑' : 'Most first ↓'}</button>`;
function ctxResort(){
  const list = document.querySelector('.ctxlist'); if (list) list.innerHTML = ctxListHTML();
  const so = document.querySelector('.ctxsort'); if (so) so.innerHTML = ctxSortHTML();
  drawCtx();
}
document.addEventListener('click', e => {
  const o = e.target.closest?.('[data-ctxorder]'), r = e.target.closest?.('[data-ctxrev]');
  if (o){ ctxOrder = o.dataset.ctxorder; localStorage.setItem('aa.ctxorder', ctxOrder); ctxResort(); }
  if (r){ ctxRev = !ctxRev; localStorage.setItem('aa.ctxrev', ctxRev ? '1' : '0'); ctxResort(); }
});
// Hovering a source lights up the words of the answer that came from it.
function lightSource(n){
  document.querySelectorAll('.tk.hs, .tk.hm').forEach(e => e.classList.remove('hs', 'hm'));
  document.querySelector('.toks')?.classList.toggle('dim', n != null);
  if (n == null) return;
  for (const l of gen.links) if (l.n === n)
    for (let i = l.from; i <= l.to; i++) document.querySelector(`.tk[data-i="${i}"]`)?.classList.add(l.kind === 'meaning' ? 'hm' : 'hs');
}
document.addEventListener('mouseover', e => {
  const li = e.target.closest?.('.ctxlist li[data-pn]');
  if (li) lightSource(+li.dataset.pn);
});
document.addEventListener('mouseout', e => {
  const li = e.target.closest?.('.ctxlist li[data-pn]');
  if (li && !li.contains(e.relatedTarget)) lightSource(null);
});
// ---- real attention, read from a small open model after the answer is written ----------
// The panel stays in a loading state until every layer is computed on the server and the
// averaged view is in the browser. From then on hovering is local: no request per word.
const attnByRid = new Map();
let attnLayer = null; // null = all layers averaged
const attnCur = () => attnByRid.get(currentRid);
const tokPos = i => gen.toks.slice(0, i).reduce((n, t) => n + t.text.length, 0);
// Each prompt part keeps its own colour (passages match the Final prompt and context list);
// how strongly a word was looked at sets how much of that colour shows.
const ATTN_TINT = Array.from({length: 256}, (_, i) => i < 5 ? '' : `color-mix(in srgb, var(--pc) ${Math.round(12 + i / 255 * 78)}%, transparent)`);
const attnPartCls = k => k.startsWith('passage:') ? 'pp' + (((+k.slice(8) - 1) % 8) + 1)
  : ({system: 'psys', question: 'pq', glue: 'pglue', tool: 'ptool', history: 'phist', answer: 'pans'})[k] || 'pglue';
const ATTN_STEPS = [['loading model', 'Load the attention model', 'the first time downloads about 1.2 GB'],
  ['reading', 'Re-read the prompt and the answer', 'one pass of Qwen3 0.6B on the CPU, a few seconds'],
  ['packing', 'Work out every layer', 'what each answer word looked at, per layer'],
  ['fetching', 'Bring it to this page', 'one download, then hovering needs no more']];
const attnJSON = async url => { const r = await fetch(url); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); };
const attnViewKey = () => attnLayer ?? 'avg';
async function attnWatch(rid){
  const a = {state: 'queued', views: new Map(), row: null, el: null}; attnByRid.set(rid, a);
  const set = patch => { Object.assign(a, patch); a.el = null; if (rid === currentRid) attnMount(); };
  for (let tries = 0; tries < 300; tries++){
    await new Promise(r => setTimeout(r, tries ? 800 : 300));
    let st; try { st = await attnJSON('/attention/' + rid); } catch { continue; }
    if (st.state === 'missing'){
      if (tries > 3) return set({state: 'error', error: 'the server no longer has this answer; ask again'});
      continue;
    }
    if (st.state !== 'ready'){
      if (st.state !== a.state) set(st);
      if (st.state === 'error' || st.state === 'unavailable') return;
      continue;
    }
    set({...st, state: 'fetching'});
    try { a.views.set('avg', await attnJSON(`/attention/${rid}/view`)); }
    catch { return set({state: 'error', error: 'the weights could not be downloaded'}); }
    set({state: 'ready'});
    for (let l = 0; l < st.layers; l++){ // the rest in the background, so switching layers is instant
      if (a.views.has(l)) continue;
      try { a.views.set(l, await attnJSON(`/attention/${rid}/view?layer=${l}`)); } catch { break; }
      if (attnLayer === l && rid === currentRid) attnPaint();
    }
    return;
  }
}
const SEG_LABEL = k => k.startsWith('passage:') ? '[' + k.slice(8) + ']' : ({system: 'Instructions', question: 'Question', answer: 'Answer so far',
  history: 'Earlier turns', tool: 'Tool results', glue: 'Labels and markup'})[k] || k;
const ATTN_HEAD = a => `<div class="t"><span>Attention · where each word looked</span></div>
  <div class="s">real attention weights from ${esc(a?.model || 'Qwen/Qwen3-0.6B')}, a smaller model that re-reads the same prompt and this answer</div>`;
function attnWaitHTML(a){
  if (!a) return ATTN_HEAD(a) + '<p class="muted">Ask a question. Once the answer is written, a small model re-reads it and records its attention.</p>';
  if (a.state === 'unavailable' || a.state === 'error') return ATTN_HEAD(a) + `<p class="muted">Not available: ${esc(a.error || a.state)}</p>`;
  const at = Math.max(0, ATTN_STEPS.findIndex(([s]) => s === a.state));
  const steps = ATTN_STEPS.map(([, name, sub], i) => `<li class="${i < at ? 'done' : i === at ? 'now' : ''}"><b>${name}</b><small>${sub}</small></li>`).join('');
  return ATTN_HEAD(a) + `<ol class="attnsteps">${steps}</ol>
    <div class="attnskel" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>`;
}
// The ready panel is built once per answer and kept: the grid can re-render around it
// without losing its scroll position or what is lit.
function attnMount(){
  const box = $('attnBox'); if (!box) return;
  const a = attnCur();
  if (a?.state !== 'ready'){ box.innerHTML = attnWaitHTML(a); return; }
  if (!a.el) a.el = attnBuild(a);
  if (box.firstElementChild !== a.el){ box.replaceChildren(a.el); a.text.scrollTop = a.scroll || 0; }
  attnPaint();
}
function attnBuild(a){
  const el = document.createElement('div');
  const opts = ['<option value="">All layers (average)</option>', ...Array.from({length: a.layers}, (_, i) => `<option value="${i}"${attnLayer === i ? ' selected' : ''}>Layer ${i + 1} of ${a.layers}</option>`)].join('');
  el.innerHTML = ATTN_HEAD(a) + `<div class="attnbar"><select aria-label="Layer">${opts}</select>
      <span class="muted attnwho">Hover an underlined word of the answer.</span><span class="muted">read in ${fmt(a.ms)}</span>
      <span class="attnhint"><span class="hv">word</span> responds to hover <span class="ro">word</span> colour only</span></div>
    <div class="attngrid"><div class="attnshare"></div>
      <div class="attntext"><div class="attndiv ro">Prompt the model read · colour only</div>${a.tokens.map((t, i) =>
        `${i === a.first ? '<div class="attndiv hv">Answer · hover any underlined word</div>' : ''}<span class="at k-${t.k} ${attnPartCls(t.k === 'passage' ? 'passage:' + t.n : t.k)}${i >= a.first ? ' hvt' : ''}" data-ti="${i}">${esc(t.t)}</span>`).join('')}</div></div>
    <p class="muted">Each answer word is written by looking back at every earlier word; the colour shows how much this word looked at each one. The very first token always soaks up a large share (an “attention sink”), so it is left out and the rest add up to 100%.</p>`;
  a.text = el.querySelector('.attntext'); a.who = el.querySelector('.attnwho'); a.shareEl = el.querySelector('.attnshare');
  a.spans = a.text.querySelectorAll('.at'); a.painted = new Int16Array(a.spans.length).fill(-1); a.qEl = null;
  a.text.addEventListener('scroll', () => { a.scroll = a.text.scrollTop; }, {passive: true});
  a.text.addEventListener('mouseover', e => {
    const ti = +e.target.closest?.('.at')?.dataset.ti;
    if (ti >= a.first) attnShow(ti - a.first, false);
  });
  el.querySelector('select').addEventListener('change', e => {
    attnLayer = e.target.value === '' ? null : +e.target.value;
    attnPaint();
  });
  return el;
}
let attnFrame = 0;
function attnShow(row, fromAnswer){ // batched to one paint per frame, however fast the pointer moves
  const a = attnCur(); if (a?.state !== 'ready' || row == null || row === a.row) return;
  a.row = row; a.follow = fromAnswer;
  cancelAnimationFrame(attnFrame); attnFrame = requestAnimationFrame(attnPaint);
}
function attnAtPos(pos){ // character `pos` of the streamed answer → the attention row covering it
  const a = attnCur(); if (a?.state !== 'ready') return;
  let row = a.tokens.length - 1 - a.first;
  for (let i = a.first; i < a.tokens.length; i++){ const t = a.tokens[i]; if (t.a != null && t.a + t.t.length > pos){ row = i - a.first; break; } }
  attnShow(row, true);
}
function attnPaint(){
  const a = attnCur(); if (a?.state !== 'ready' || !a.el || a.row == null) return;
  const v = a.views.get(attnViewKey());
  if (!v){ a.who.textContent = 'Fetching this layer…'; return; }
  const q = a.first + a.row, h = v.heat[a.row], sp = a.spans;
  for (let i = 0; i < sp.length; i++){ // only the spans whose colour changes are touched
    const lvl = i < h.length ? h[i] : -2;
    if (a.painted[i] === lvl) continue;
    if (a.painted[i] === -2 || lvl === -2) sp[i].classList.toggle('after', lvl === -2);
    a.painted[i] = lvl;
    sp[i].style.background = lvl >= 0 ? ATTN_TINT[lvl] : '';
  }
  a.qEl?.classList.remove('qtok'); a.qEl = sp[q]; a.qEl?.classList.add('qtok');
  const tok = a.tokens[q].t;
  a.who.innerHTML = `<b>“${esc(tok.trim() || (tok.includes("\n") ? "↵" : "␣"))}”</b> · sink ${pct(v.sink[a.row])}`;
  a.share = Object.fromEntries(v.parts.map((p, i) => [p, v.share[a.row][i]]));
  const top = Object.entries(a.share).sort((x, y) => y[1] - x[1]).slice(0, 9), hi = top[0]?.[1] || 1;
  a.shareEl.innerHTML = top.map(([k, val]) => `<div class="ash ${attnPartCls(k)}"><span><s></s>${esc(SEG_LABEL(k))}</span><i style="transform:scaleX(${val / hi})"></i><b>${pct(val)}</b></div>`).join('');
  document.querySelectorAll('.ctxlist li[data-pn] .attnw').forEach(w => { w.innerHTML = attnShareOf(+w.closest('li').dataset.pn); });
  if (a.follow){ // hovering the answer above: bring the word it looked at most into view
    let best = 0; for (let i = 1; i < h.length; i++) if (h[i] > h[best]) best = i;
    const el = sp[best], box = a.text;
    if (el && (el.offsetTop < box.scrollTop || el.offsetTop > box.scrollTop + box.clientHeight - 24))
      box.scrollTo({top: el.offsetTop - box.clientHeight / 3, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
  }
}
function attnShareOf(n){
  const v = attnCur()?.share?.['passage:' + n];
  return v == null ? '' : `<div class="m attn">attention ${pct(v)}</div><div class="bar attn"><i style="transform:scaleX(${Math.min(1, v * 2)})"></i></div>`;
}
function ctxItem(p, k = 0){
  const hot = gen.sel != null && linksFor(gen.sel).some(l => l.n === p.n);
  const sims = gen.passages.map(x => x.sim).filter(x => x != null);
  const lo = Math.min(...sims), hi = Math.max(...sims);
  const w = p.sim == null ? 0 : hi > lo ? 0.15 + 0.85 * (p.sim - lo) / (hi - lo) : 1;
  const used = useScore(p);
  return `<li class="${hot ? 'hot' : ''}${ctxOrder === 'use' && !used ? ' unused' : ''} pp${((p.n - 1) % 8) + 1}" data-pn="${p.n}"><div class="h"><i class="rk">${k + 1}</i><b>[${p.n}]</b><span title="${esc(p.section)}">${esc(p.section || p.source)}</span></div>
    <div class="m">${esc(p.source)}${p.cites ? ` · cited ${p.cites}×` : ''}${p.copied ? ` · ${p.copied} copied` : ''}${p.sim != null ? ` · ${p.sim.toFixed(2)}` : ''}</div>
    <div class="bar"><i style="transform:scaleX(${w})"></i></div><div class="attnw">${attnShareOf(p.n)}</div></li>`;
}
function tokCls(t){
  const c = t.p == null ? '' : t.p < 0.5 ? 'c1' : t.p < 0.9 ? 'c2' : '';
  return [c, t.copy ? 'cp' : '', t.cite ? 'ct' : '', gen.sel === t.i ? 'on' : ''].join(' ');
}
const tokHTML = t => `<span class="tk ${tokCls(t)}" data-i="${t.i}">${esc(t.text)}</span>`;
const linksFor = i => gen.links.filter(l => l.from <= i && i <= l.to);
const pct = p => p == null ? '–' : (p * 100 >= 99.95 ? '100' : (p * 100).toFixed(p < 0.1 ? 1 : 0)) + '%';
function tokInfo(){
  const t = gen.toks[gen.sel ?? -1];
  if (!t) return '<p class="muted">Hover a token to see how sure the model was, what else it considered, and which passage it came from. Click to pin.</p>';
  const why = [];
  for (const l of linksFor(t.i)){
    if (l.kind === 'cite') why.push(`Cites passage <b>[${l.n}]</b> directly.`);
    if (l.kind === 'copy') why.push(`Part of a phrase copied word for word from <b>[${l.n}]</b>: “${esc(l.words)}”.`);
    if (l.kind === 'meaning'){
      const order = l.sims.map((v, j) => [v, j + 1]).sort((a, b) => b[0] - a[0]);
      why.push(`Its sentence is closest in meaning to <b>[${l.n}]</b> (${order[0][0].toFixed(2)}; next is [${order[1]?.[1] ?? '–'}] at ${order[1]?.[0].toFixed(2) ?? '–'}).`);
    }
  }
  const seen = new Set(), dedup = why.filter(w => !seen.has(w) && seen.add(w));
  return `<div class="tokinfo"><div><b>“${esc(t.text)}”</b> · token ${t.i + 1} · ${pct(t.p)} sure${gen.pinned ? ' · pinned' : ''}</div>
    ${t.alts?.length ? `<div class="alts">${t.alts.map(([a, p]) => `<span>${esc(JSON.stringify(a))}</span><i style="transform:scaleX(${p ?? 0})"></i><span>${pct(p)}</span>`).join('')}</div>` : ''}
    ${dedup.length ? `<ul class="why">${dedup.map(w => `<li>${w}</li>`).join('')}</ul>` : '<p class="muted">No direct link to a passage: wording from the model itself, or its sentence isn\'t finished yet.</p>'}</div>`;
}
function onToken(ev){
  const t = {i: ev.i ?? gen.toks.length, text: ev.text, p: ev.p, alts: ev.alts};
  gen.toks.push(t);
  $('toks')?.insertAdjacentHTML('beforeend', tokHTML(t).replace('class="tk', 'class="tk new'));
  const c = $('tokcount'); if (c) c.textContent = gen.toks.length;
}
function onLink(l){
  gen.links.push(l); gen.recent.push(l); if (gen.recent.length > 6) gen.recent.shift();
  for (let i = l.from; i <= l.to; i++){
    const t = gen.toks[i]; if (!t) continue;
    if (l.kind === 'copy') t.copy = true;
    if (l.kind === 'cite') t.cite = true;
    const el = document.querySelector(`.tk[data-i="${i}"]`); if (el) el.className = 'tk ' + tokCls(t);
  }
  const p = gen.passages.find(x => x.n === l.n);
  if (p && l.kind === 'cite') p.cites++;
  if (p && l.kind === 'copy') p.copied++;
  if (p && l.kind === 'meaning') p.meant = (p.meant || 0) + 1;
  if (l.kind === 'meaning') l.sims.forEach((v, j) => { if (gen.passages[j]) gen.passages[j].sim = v; });
  const list = document.querySelector('.ctxlist'); if (list && !list.matches(':hover')) list.innerHTML = ctxListHTML();
  drawCtx();
}
function selectTok(i, pin){
  if (pin) gen.pinned = !(gen.pinned && gen.sel === i);
  else if (gen.pinned) return;
  gen.sel = i;
  document.querySelectorAll('.tk.on').forEach(e => e.classList.remove('on'));
  document.querySelector(`.tk[data-i="${i}"]`)?.classList.add('on');
  const info = $('tokinfo'); if (info) info.innerHTML = tokInfo();
  const list = document.querySelector('.ctxlist'); if (list) list.innerHTML = ctxListHTML();
  drawCtx();
}
document.addEventListener('mouseover', e => {
  const t = e.target.closest?.('.tk'); if (t){ selectTok(+t.dataset.i, false); if (!gen.pinned || gen.sel === +t.dataset.i) attnAtPos(tokPos(+t.dataset.i)); }
});
document.addEventListener('click', e => { const t = e.target.closest?.('.tk'); if (t) selectTok(+t.dataset.i, true); });
function drawCtx(){
  const g = $('ctx'); if (!g) return;
  g.innerHTML = '';
  if (!expanded.generation) return;
  const lines = gen.sel != null ? linksFor(gen.sel).map(l => [l, 1]) : gen.recent.map((l, k, a) => [l, 0.25 + 0.75 * (k + 1) / a.length]);
  const seen = new Set();
  for (const [l, op] of lines){
    const key = l.kind + l.n + ':' + l.to; if (seen.has(key)) continue; seen.add(key);
    const tk = document.querySelector(`.tk[data-i="${gen.sel ?? l.to}"]`), li = document.querySelector(`.ctxlist li[data-pn="${l.n}"]`);
    if (!tk || !li) continue;
    // Lines leave from the left edge of the answer text at the token's line, so they never cross the text.
    const A = rectOf(tk), T = rectOf($('toks')), B = rectOf(li);
    if (B.x + B.w > T.x - 12) continue; // stacked (narrow screens): no room for a line between them
    const x1 = T.x - 6, y1 = A.y + A.h / 2, x2 = B.x + B.w, y2 = B.y + B.h / 2, m = (x1 + x2) / 2;
    const path = document.createElementNS(NS, 'path');
    path.setAttribute('d', `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}`);
    path.setAttribute('class', 'ctxl ' + l.kind); path.style.opacity = op;
    g.appendChild(path);
  }
}

function drawVector(){
  const c = $('vec'), v = data.embed?.vector;
  if (!c || !v) return;
  const ctx = c.getContext('2d'), max = Math.max(...v.map(Math.abs)) || 1;
  const pos = [220, 154, 108], neg = [125, 155, 224], paper = [246, 244, 239];
  v.forEach((x, i) => {
    const a = Math.min(1, Math.abs(x) / max) ** 0.7, col = x >= 0 ? pos : neg;
    const rgb = col.map((ch, j) => Math.round(paper[j] + (ch - paper[j]) * a));
    ctx.fillStyle = `rgb(${rgb})`; ctx.fillRect(i % 32, Math.floor(i / 32), 1, 1);
  });
  c.style.aspectRatio = `32 / ${c.height}`;
}

// ---- wires ------------------------------------------------------------------------
const dia = $('dia'), wires = $('wires');
let edgeEls = {};
function boxEl(id){ return dia.querySelector(`[data-box="${id}"]`); }
function rectOf(el){ // relative to the diagram, ignoring entrance transforms
  let x = 0, y = 0, e = el;
  while (e && e !== dia){ x += e.offsetLeft; y += e.offsetTop; e = e.offsetParent; }
  return {x, y, w: el.offsetWidth, h: el.offsetHeight};
}
function edgePath(a, b){
  const A = rectOf(a), B = rectOf(b);
  if (B.y >= A.y + A.h - 4){ // below: bottom centre to top centre
    const x1 = A.x + A.w/2, y1 = A.y + A.h, x2 = B.x + B.w/2, y2 = B.y, m = (y1 + y2)/2;
    return Math.abs(x1 - x2) < 1 ? `M${x1},${y1} L${x2},${y2}` : `M${x1},${y1} C${x1},${m} ${x2},${m} ${x2},${y2}`;
  }
  const left = B.x >= A.x; // beside: side to side, at the top band of the cards
  const y1 = A.y + 22, y2 = B.y + 22;
  const x1 = left ? A.x + A.w : A.x, x2 = left ? B.x : B.x + B.w, m = (x1 + x2)/2;
  return `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}`;
}
function edgeList(){
  const set = new Map();
  for (const [to, froms] of Object.entries(FEEDS)) for (const f of froms){
    const a = boxOf(f), b = boxOf(to);
    // Expanded retrieval reads left to right: Embed → Retrieve → Rerank, so no API → Retrieve shortcut.
    if (expanded.retrieval && a === 'api' && b === 'retrieve') continue;
    if (a !== b) set.set(a + '>' + b, [a, b, NODES[to].cls]);
  }
  return [...set.values()];
}
function layoutWires(){
  for (const w of [wires, $('wires2')]){ w.setAttribute('width', dia.offsetWidth); w.setAttribute('height', dia.offsetHeight); }
  $('edges').innerHTML = ''; $('glows').innerHTML = ''; edgeEls = {};
  const add = (id, d, cls, color) => {
    const p = document.createElementNS(NS, 'path'); p.setAttribute('d', d); p.setAttribute('class', 'edge ' + cls); $('edges').appendChild(p);
    const g = document.createElementNS(NS, 'g'); g.setAttribute('class', color); $('glows').appendChild(g);
    const gl = document.createElementNS(NS, 'path'); gl.setAttribute('d', d); gl.setAttribute('class', 'glow'); g.appendChild(gl);
    edgeEls[id] = {glow: gl, group: g, d};
  };
  for (const [a, b, cls] of edgeList()){
    const A = boxEl(a), B = boxEl(b);
    const cross = WHERE[a] && WHERE[b] && WHERE[a] !== WHERE[b] ? 'cross' : '';
    if (A && B) add(a + '>' + b, edgePath(A, B), cross, cls);
  }
  const ans = boxEl('answer'), cli = boxEl('client');
  if (ans && cli){
    // back up the left edge of the dense lane, past the stage labels
    const lane = dia.querySelector('.cell.dense'), A = rectOf(ans), C = rectOf(cli), r = 14;
    const L = lane ? rectOf(lane).x - 8 : 8, ya = A.y + A.h / 2, yc = C.y + C.h / 2;
    add('answer>client', `M${A.x},${ya} H${L + r} Q${L},${ya} ${L},${ya - r} V${yc + r} Q${L},${yc} ${L + r},${yc} H${C.x}`, 'ret', 'app');
  }
  paint(); drawCtx(); drawInfra();
}
new ResizeObserver(() => layoutWires()).observe(dia);

// ---- live state ------------------------------------------------------------------
const requests = new Map(); // rid -> {seen, active, lit:Set('a>b' raw), path}
function paint(){
  const active = new Set(), seen = new Set(), lit = new Set();
  for (const r of requests.values()){
    r.active.forEach(n => active.add(boxOf(n)));
    r.seen.forEach(n => seen.add(boxOf(n)));
    r.lit.forEach(e => { const [a, b] = e.split('>'); if (e === 'answer>client') lit.add(e); else if (boxOf(a) !== boxOf(b)) lit.add(boxOf(a) + '>' + boxOf(b)); });
  }
  dia.querySelectorAll('[data-box]').forEach(el => {
    const id = el.dataset.box;
    el.classList.toggle('active', active.has(id) || (!!idx.running && INDEX_BOXES.has(id)));
    el.classList.toggle('visited', seen.has(id) && !active.has(id));
  });
  for (const [id, e] of Object.entries(edgeEls)) e.glow.classList.toggle('on', lit.has(id));
}
function spark(raw){
  if (reduce) return;
  let id = raw;
  if (raw !== 'answer>client'){ const [a, b] = raw.split('>'); if (boxOf(a) === boxOf(b)) return; id = boxOf(a) + '>' + boxOf(b); }
  const e = edgeEls[id]; if (!e) return;
  const c = document.createElementNS(NS, 'circle'); c.setAttribute('r', 2.6); c.setAttribute('class', 'spark'); e.group.appendChild(c);
  const m = document.createElementNS(NS, 'animateMotion');
  for (const [k, v] of Object.entries({dur: '0.32s', path: e.d, fill: 'freeze', begin: 'indefinite', calcMode: 'spline', keyTimes: '0;1', keySplines: '.2 .8 .2 1'})) m.setAttribute(k, v);
  c.appendChild(m); m.beginElement(); setTimeout(() => c.remove(), 420);
}
function setMs(node, ms, err){
  const el = boxEl(boxOf(node)); if (!el) return;
  const m = el.querySelector('.ms'); if (!m) return;
  m.textContent = err ? 'error' : fmt(ms); m.classList.add('shown');
}

const DETAIL_OF = {client: ['client'], api: ['api'], embed: ['embed', 'client', 'prompt'], vector: ['retrieve', 'fuse'], keyword: ['retrieve', 'prompt', 'terms', 'fuse'],
  fusion: ['fusion', 'fuse'], prompt: ['prompt'], tools: ['tools', 'prompt'], generate: ['generate', 'ctx'], answer: ['answer', 'client', 'prompt']};

const INDEX_BOXES = new Set(['source', 'extract', 'chunk', 'embed_docs', 'store', 'tokens', 'fts', 'files', 'vecstore']);
const INDEX_NODES = new Set(['ingest', 'source', 'extract', 'chunk', 'embed_docs', 'store']);
function onEvent(ev){
  if (INDEX_NODES.has(ev.node)){
    onIndexEvent(ev);
    if (ev.node === 'ingest'){ if (ev.state !== 'start') setTimeout(() => { requests.delete(ev.rid); paint(); }, 1600); return; }
    if (ev.state === 'end' && ev.ms != null) setMs(ev.node, ev.ms);
    return;
  }
  lightInfra(ev);
  let r = requests.get(ev.rid);
  if (!r){ r = {seen: new Set(), active: new Set(), lit: new Set(), path: ev.path}; requests.set(ev.rid, r); }
  if (ev.node === 'client' && ev.state === 'start'){ // a new request becomes the one the expanded views follow
    currentRid = ev.rid; data = {}; genText = '';
    dataByRid.set(ev.rid, data); logByRid.set(ev.rid, []); trimHistory();
    gen = newGen(); genStateByRid.set(ev.rid, gen); drawCtx();
    ['client','api','embed','terms','retrieve','fusion','fuse','prompt','generate','answer'].forEach(refreshDetail);
    dia.querySelectorAll('.ms').forEach(m => m.classList.remove('shown'));
  }
  const mine = ev.rid === currentRid;
  if (ev.state === 'skip'){
    if (mine){ data[ev.node] = {skipped: ev.reason}; (DETAIL_OF[ev.node] || []).forEach(refreshDetail); logEvent(ev); }
    const el = boxEl(boxOf(ev.node)); const m = el?.querySelector('.ms'); if (m){ m.textContent = 'off'; m.classList.add('shown'); }
    return;
  }

  if (ev.state === 'link'){ if (mine) onLink(ev); return; }
  if (ev.state === 'token'){
    if (mine) onToken(ev);
    if (mine){ genText += ev.text; genByRid.set(ev.rid, genText); const s = $('stream'); if (s){ s.textContent = genText; s.scrollTop = s.scrollHeight; } }
    const st = chats.get(ev.rid);
    if (st && st.paced && pace !== 'live'){ st.mirror = (st.mirror || '') + ev.text; st.body.innerHTML = withCites(st.mirror, true, sentOf(st)); toBottom(); }
    return;
  }
  logEvent(ev);
  if (mine){
    const {rid, node, state, t, ...rest} = ev;
    if (node === 'generate' && state === 'first_token') rest.first_ms = rest.ms, delete rest.ms;
    if (node === 'generate' && state === 'start' && ev.passages) gen.passages = ev.passages.map(p => ({...p, cites: 0, copied: 0, sim: null}));
    data[node] = Object.assign(data[node] || {}, rest);
    if (node === 'tools'){ if (state === 'start') data.toolsLog = []; (data.toolsLog ||= []).push({state, ...rest}); }
  }

  if (ev.state === 'start'){
    for (const f of FEEDS[ev.node] || []) if (r.seen.has(f)){ r.lit.add(f + '>' + ev.node); spark(f + '>' + ev.node); }
    r.active.add(ev.node); r.seen.add(ev.node);
    if (ev.path) r.path = ev.path;
  } else if (ev.node === 'tools' && ev.state !== 'end' && ev.state !== 'error'){
    // calls and results arrive while the step is still running
  } else if (ev.state === 'first_token'){
    if (mine) refreshDetail('generate');
    return;
  } else {
    r.active.delete(ev.node);
    if (ev.node !== 'client') setMs(ev.node, ev.ms, ev.state === 'error');
    if (ev.node === 'client'){
      if (ev.state !== 'error') attnWatch(ev.rid);
      r.lit.add('answer>client'); spark('answer>client');
      const last = $('last');
      last.textContent = (ev.state === 'error' ? 'Failed · ' : 'Request ') + ev.rid + ' · ' + (r.path || '') + ' · ' + fmt(ev.ms);
      last.style.animation = 'none'; void last.offsetWidth; last.style.animation = '';
      setTimeout(() => { requests.delete(ev.rid); paint(); }, 1600);
      const st = chats.get(ev.rid); if (st){ st.pacedDone = true; finishChat(st); }
    }
  }
  if (mine && ev.state !== 'start' || mine && ['embed','client','api','generate'].includes(ev.node)) (DETAIL_OF[ev.node] || []).forEach(refreshDetail);
  paint();
}

// ---- playback: live, slow or one step at a time ------------------------------
let pace = localStorage.getItem('aa.pace') || 'live';
const queue = [];
let timer = null, waiting = false;
const recByRid = new Map();
let lastRec = null, replays = 0;
const isStep = ev => ev.state !== 'token' && ev.state !== 'link' && !INDEX_NODES.has(ev.node) && ev.state !== 'skip' && ev.node !== 'source' && ev.node !== 'api' && ev.node !== 'answer'
  && (ev.state !== 'start' || ev.node === 'client' || ev.node === 'ingest');
function dwell(ev){
  if (ev.state === 'token') return 35;
  if (ev.state === 'link') return 0;
  if (ev.state === 'skip' || ev.node === 'source') return 60;
  if (ev.state === 'start') return 260;
  return INDEX_NODES.has(ev.node) ? 380 : 760;
}
function enqueue(ev, record = true){
  if (record && !INDEX_NODES.has(ev.node)){
    let rec = recByRid.get(ev.rid);
    if (!rec){ rec = []; recByRid.set(ev.rid, rec); if (recByRid.size > 6) recByRid.delete(recByRid.keys().next().value); }
    rec.push(ev);
    if (ev.node === 'client' && ev.state !== 'start'){ lastRec = rec; $('replayBtn').disabled = false; }
  }
  // Indexing is many small steps per file: it always plays live, or a rebuild would take minutes to replay.
  if (INDEX_NODES.has(ev.node)){ onEvent(ev); return; }
  queue.push(ev); pump();
}
function pump(){
  if (timer || waiting) return;
  if (pace === 'live'){ while (queue.length) onEvent(queue.shift()); updateBar(); return; }
  if (!queue.length){ updateBar(); return; }
  if (pace === 'step' && isStep(queue[0])){ waiting = true; updateBar(); return; }
  const ev = queue.shift(); onEvent(ev);
  timer = setTimeout(() => { timer = null; pump(); }, dwell(ev));
  updateBar();
}
function stepLabel(ev){
  if (ev.node === 'ingest') return 'start indexing';
  const t = (NODES[ev.node]?.title || ev.node).toLowerCase();
  if (ev.node === 'client') return ev.state === 'start' ? 'question arrives' : 'answer delivered';
  if (ev.state === 'first_token') return 'first token';
  if (ev.state === 'error') return t + ' failed';
  return t + (ev.state === 'start' ? ' starts' : ' result');
}
function updateBar(){
  const nb = $('nextBtn');
  nb.hidden = pace !== 'step'; nb.disabled = !waiting;
  nb.textContent = waiting ? `Next: ${stepLabel(queue[0])} →` : 'Next step →';
  const steps = queue.filter(isStep).length;
  $('qcount').textContent = pace !== 'live' && steps ? `${steps} step${steps > 1 ? 's' : ''} to go` : '';
  dia.querySelectorAll('.node.next').forEach(n => n.classList.remove('next'));
  if (waiting){ const el = boxEl(boxOf(queue[0].node)); if (el) el.classList.add('next'); }
}
function setPace(p){
  pace = p; localStorage.setItem('aa.pace', p);
  document.querySelectorAll('[data-pace]').forEach(b => b.setAttribute('aria-checked', b.dataset.pace === p));
  if (p !== 'step') waiting = false;
  if (p === 'live') for (const st of chats.values()) finishChat(st);
  pump();
}
document.querySelectorAll('[data-pace]').forEach(b => b.addEventListener('click', () => setPace(b.dataset.pace)));
$('nextBtn').addEventListener('click', () => {
  if (!waiting) return;
  waiting = false; onEvent(queue.shift());
  timer = setTimeout(() => { timer = null; pump(); }, 120);
  updateBar();
});
$('replayBtn').addEventListener('click', () => {
  if (!lastRec) return;
  if (pace === 'live') setPace('slow');
  const rid = lastRec[0].rid + '·r' + (++replays);
  lastRec.forEach(ev => enqueue({...ev, rid}, false));
});

// ---- the trace: every step of the question on screen, in order -------------------
function describe(ev){
  const x = ev;
  if (ev.state === 'error') return [`<b>${esc(NODES[ev.node]?.title || ev.node)}</b> failed`, esc(ev.error || '')];
  if (ev.state === 'skip') return [`<b>${esc(NODES[ev.node]?.title || ev.node)}</b> skipped`, esc(ev.reason || '')];
  switch (ev.node + ':' + ev.state){
  case 'client:start':      return ['<b>Question received</b>', esc(x.path || '')];
  case 'embed:end':         return [`<b>Embedded</b> the question into ${x.dims} numbers`, fmt(x.ms)];
  case 'vector:end':        return [`<b>Vector search</b> compared ${x.scanned} passages, kept ${x.candidates}`, fmt(x.ms)];
  case 'keyword:end': {
    const all = queryTerms(x.query || dataByRid.get(x.rid)?.keyword?.query), terms = all.filter(t => !STOP.has(t)), common = all.length - terms.length;
    return [`<b>Keyword search</b> for ${esc(terms.join(', ') || all.join(', '))}${terms.length && common ? ` (+${common} common word${common > 1 ? 's' : ''})` : ''}, kept ${x.candidates}`, fmt(x.ms)];
  }
  case 'fusion:end':        return [`<b>Fused</b> both lists; kept the top ${x.k}`, fmt(x.ms)];
  case 'prompt:end':        return [`<b>Built the prompt</b>: ${promptTokens(dataByRid.get(x.rid) || {prompt: x})}`, ''];
  case 'generate:start':    return [`<b>Sent to</b> ${esc((x.model || '').replace(/-q\d.*$/, ''))}`, ''];
  case 'generate:first_token': return ['<b>First token</b> back from the model', fmt(x.ms)];
  case 'generate:end':      return [`<b>Generated</b> ${x.pieces} tokens`, fmt(x.ms)];
  case 'client:end':        return ['<b>Answer delivered</b>', fmt(x.ms)];
  }
  return null;
}
function logEvent(ev){
  const log = logByRid.get(ev.rid), line = describe(ev);
  if (!log || !line) return;
  log.push({t: ev.t, node: ev.node, html: line[0], ms: line[1]});
  if (ev.rid === currentRid) renderLog();
}
function renderLog(){
  const log = logByRid.get(currentRid) || [], t0 = log[0]?.t || 0;
  $('tracelog').innerHTML = log.length ? log.map((e, i) => `<li style="animation-delay:${Math.min(i, 8) * 24}ms"><button type="button" data-node="${e.node}">
      <span class="off">+${((e.t - t0) / 1000).toFixed(2)}s</span><span class="what">${e.html}${e.ms ? ` <span class="muted">· ${e.ms}</span>` : ''}</span></button></li>`).join('')
    : '<li class="wait">Ask a question, then come back here to follow it step by step.</li>';
}
$('tracelog').addEventListener('click', e => {
  const b = e.target.closest('[data-node]'); if (!b) return;
  const el = boxEl(boxOf(b.dataset.node)); if (!el) return;
  el.scrollIntoView({block: 'center', behavior: reduce ? 'auto' : 'smooth'});
  el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1400);
});
function trimHistory(){
  for (const m of [dataByRid, genByRid, logByRid, genStateByRid]) while (m.size > 8) m.delete(m.keys().next().value);
}
function showRequest(rid){ // put an earlier question back on the diagram
  if (rid === currentRid || !dataByRid.has(rid)) return;
  currentRid = rid; data = dataByRid.get(rid); genText = genByRid.get(rid) || ''; gen = genStateByRid.get(rid) || newGen();
  renderGrid(); requestAnimationFrame(layoutWires); renderLog();
}

// ---- tracing a cited passage back through every step ---------------------------
function lineage(rid, n){
  const d = dataByRid.get(rid), st = chats.get(rid), f = d?.fusion?.final?.[n - 1], src = st?.sources?.[n - 1];
  if (!f) return `<div class="lineage"><h3>Passage [${n}]</h3><p class="muted">This answer's steps weren't captured on this page.</p></div>`;
  const [file, ord] = f.id.split('#'), c = d.fusion.c;
  const vh = d.vector?.top?.find(h => h.id === f.id), kh = d.keyword?.top?.find(h => h.id === f.id);
  const parts = [f.vector_rank, f.keyword_rank].filter(Boolean).map(r => `1/(${c}+${r})`);
  return `<div class="lineage"><h3>How passage [${n}] got into the answer</h3>
    <ol>
      <li>Indexed from <b>${esc(file)}</b> as chunk ${esc(ord)}, under “${esc(f.section || 'no heading')}”.</li>
      <li>${f.vector_rank ? `Vector search ranked it <b>#${f.vector_rank}</b> of ${d.vector?.candidates ?? 30}${vh ? ` (cosine ${vh.score.toFixed(3)})` : ''}.` : 'Vector search did not return it.'}</li>
      <li>${f.keyword_rank ? `Keyword search ranked it <b>#${f.keyword_rank}</b> of ${d.keyword?.candidates ?? 30}${kh ? ` (BM25 ${kh.score.toFixed(2)})` : ''}.` : 'Keyword search did not return it.'}</li>
      <li>Fusion scored it <span class="math">${parts.join(' + ')} = ${f.score.toFixed(4)}</span>, placing it <b>#${n}</b> of ${d.fusion.k}.</li>
      <li>Put in the prompt as passage <b>[${n}]</b>, and the model cited it.</li>
    </ol>
    <div class="snip">${(AA.mdLite || esc)((src?.text || f.snippet || '').slice(0, 320))}…</div></div>`;
}
function traceCitation(rid, n){
  showRequest(rid);
  const f = dataByRid.get(rid)?.fusion?.final?.[n - 1];
  selected = f ? {rid, id: f.id, n} : null;
  if (![6, 7, 8].every(n => openRows.has(n))){ [6, 7, 8].forEach(n => openRows.add(n)); saveRows(); renderAll(); }
  else ['retrieve', 'fusion', 'prompt'].forEach(refreshDetail);
  $('lineage').innerHTML = lineage(rid, n);
  setTab('trace');
  const fb = boxEl('prompt');
  if (fb){ fb.scrollIntoView({block: 'start', behavior: reduce ? 'auto' : 'smooth'});
    const m = fb.querySelector('.seg.sel'), pre = fb.querySelector('.fptext');
    if (m && pre) pre.scrollTop = m.offsetTop - pre.offsetTop - 12;
    if (m) hoverSeg(fpSegs[+m.dataset.seg], true); }
}
function setTab(t){
  for (const x of ['chat', 'trace']){
    $('tab-' + x).setAttribute('aria-selected', x === t); $('pane-' + x).hidden = x !== t;
  }
  if (t === 'trace') renderLog();
}
$('tab-chat').addEventListener('click', () => setTab('chat'));
$('tab-trace').addEventListener('click', () => setTab('trace'));

// ---- connection + health -----------------------------------------------------
function connect(){
  const es = new EventSource('/events');
  es.onopen = () => { $('dot').classList.add('live'); health(); };
  es.onmessage = m => {
    const ev = JSON.parse(m.data);
    AA.emit(ev);
    if (ev.sim) return;
    for (const e of gridEvents(ev)) if (NODES[e.node] || INDEX_NODES.has(e.node)) enqueue(e); // others belong to other tabs
  };
  es.onerror = () => { $('dot').className = 'dot bad'; $('status').textContent = 'reconnecting'; };
}
async function health(){
  try {
    const [i, r] = await Promise.all([fetch('/info').then(x => x.json()), fetch('/ready')]);
    $('dot').className = 'dot live ' + (r.ok ? 'ok' : 'bad');
    $('status').textContent = (r.ok ? 'Ready' : 'Not ready') + ' · ' + i.chat_model.replace(/-q\d.*$/, '');
  } catch { $('dot').className = 'dot bad'; $('status').textContent = 'server unreachable'; }
}

// ---- chat --------------------------------------------------------------------
const thread = $('thread'), q = $('q'), send = $('send');
// [n] becomes a link only when passage n was really sent to the model (max = how many were sent).
const withCites = (t, streaming, max = Infinity) => esc(streaming ? t.replace(/\[\d*$/, '') : t)
  .replace(/`([^`\n]+)`/g, '<code>$1</code>')
  .replace(/\[(\d+)\]/g, (m, n) => +n >= 1 && +n <= max ? `<button type="button" class="cite" data-n="${n}" title="Trace passage ${n}">${n}</button>`
    : `<span class="cite dead" title="No passage ${n} was sent to the model">${n}</span>`);
const sentOf = st => st.sent ?? st.sources.length;
const chats = new Map(); // rid -> chat message state
function finishChat(st){
  if (!st.fetched || st.done) return;
  if (st.paced && pace !== 'live' && !st.pacedDone) return;
  st.done = true;
  // for the Challenges tab: what came back, and with which switches
  AA.emit({node: 'chat', state: 'done', rid: st.rid, question: st.question, text: st.text, sources: st.sources,
    citations: st.citations, sent: sentOf(st), switches: {...sw}});
  if (st.question && st.text){
    (st.user?.history || AA.history).push({role: 'user', content: st.question}, {role: 'assistant', content: st.text});
    AA.emit({node: 'ui', state: 'history'});
  }
  st.body.innerHTML = st.text ? withCites(st.text, false, sentOf(st)) : '<span class="state">No answer came back.</span>';
  if (st.sources.length){
    const d = document.createElement('details'); d.className = 'srcs';
    const cited = st.citations.filter(n => n <= sentOf(st));
    d.innerHTML = `<summary>${sentOf(st) ? `${st.sources.length} source${st.sources.length > 1 ? 's' : ''}${cited.length ? ' · ' + cited.length + ' cited' : ''}`
      : `${st.sources.length} found · none sent to the model (passages switched off)`}</summary><ol>` +
      st.sources.map(s => `<li class="${st.citations.includes(s.n) ? 'cited' : ''}">${esc(s.section || s.source)} <span class="mono">${esc(s.source)}</span></li>`).join('') + '</ol>';
    st.am.appendChild(d);
  }
  toBottom();
}
thread.addEventListener('click', e => {
  const c = e.target.closest('.cite'), m = c?.closest('[data-rid]');
  if (c && m) traceCitation(m.dataset.rid, +c.dataset.n);
});
const div = (cls, html) => { const d = document.createElement('div'); d.className = cls; if (html != null) d.innerHTML = html; return d; };
const toBottom = () => { thread.scrollTop = thread.scrollHeight; };

function grow(){ q.style.height = 'auto'; q.style.height = Math.min(q.scrollHeight, 140) + 'px'; }
q.addEventListener('input', () => { grow(); syncSend(); });
q.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing){ e.preventDefault(); $('composer').requestSubmit(); }
});
// "Ask the guide about this step": switch to the guide and ask the chat to explain the step.
document.addEventListener('click', e => {
  const b = e.target.closest?.('[data-askstep]'); if (!b) return;
  if (AA.collections?.some(c => c.slug === 'pocketrag-guide') && AA.collection !== 'pocketrag-guide') AA.useCollection('pocketrag-guide');
  ask(`Explain the ${b.dataset.askstep} step`);
});
// Starter questions that the chosen knowledge base can answer.
const SUGS = {
  'pocketrag-guide': ['Explain the fusion step', 'What does the Generate node do?', 'How do I add my own documents?',
    'Remind me to review the README tomorrow at 9am'],
  'fastapi-docs': ['How do I read a cookie in FastAPI?', 'My React app on localhost:3000 is blocked when it calls my API. How do I allow it?',
    'How do I run a task after returning a response?'],
};
function renderSugs(){
  const box = document.querySelector('#empty .sugs'); if (!box) return;
  const qs = SUGS[AA.collection] || ['What are these documents about?', 'Summarise the main points', 'What is 37 × 91?'];
  box.innerHTML = qs.map(q => `<button class="sug" type="button">${esc(q)}</button>`).join('');
}
document.addEventListener('click', e => { const b = e.target.closest?.('.sug'); if (b) ask(b.textContent); });
$('composer').addEventListener('submit', e => { e.preventDefault(); if (q.value.trim()) ask(q.value.trim()); });

// ---- the Tools tab's tools, offered to the chat model (search_docs is left out: retrieval already ran)
let toolNames = [];
const chatTools = () => { const off = new Set(JSON.parse(localStorage.getItem('aa.mcp.off') || '[]')); return toolNames.filter(n => n !== 'search_docs' && !off.has(n)); };
async function loadToolNames(){ try { toolNames = (await (await fetch('/mcp/tools')).json()).tools.map(t => t.name); refreshDetail('tools'); } catch {} }
AA.on(ev => { // show tool use inside the chat answer
  if (ev.node !== 'tools' || (ev.state !== 'result')) return;
  const st = chats.get(ev.rid); if (!st) return;
  let box = st.am.querySelector('.toolsused');
  if (!box){ box = div('toolsused'); st.am.insertBefore(box, st.am.lastChild); }
  const call = ev.name;
  box.appendChild(div('toolchip' + (ev.error ? ' err' : ''), `<span>used</span> <code>${esc(call)}</code> → ${esc(ev.result.length > 80 ? ev.result.slice(0, 80) + '…' : ev.result)}`));
});

// ---- several people in one chat: each has their own memory, and they can ask at the same time
const NAMES = ['You', 'Sam', 'Priya', 'Alex', 'Mo'];
const chatUsers = [{n: 0, name: 'You', history: [], busy: false}];
let cur = chatUsers[0];
AA.history = cur.history;
function renderUsers(){
  $('users').innerHTML = chatUsers.map(u => `<button type="button" role="radio" aria-checked="${u === cur}" data-user="${u.n}" class="k${u.n + 1}">
    <i class="kdot"></i>${esc(u.name)}${u.busy ? '<span class="typing" aria-label="waiting for an answer">…</span>' : ''}</button>`).join('') +
    (chatUsers.length < NAMES.length ? '<button type="button" id="addUser" title="Add another person to the chat">+ person</button>' : '');
  $('allBtn').hidden = chatUsers.length < 2;
}
function pickUser(u){ cur = u; AA.history = u.history; renderUsers(); syncSend(); AA.emit({node: 'ui', state: 'history'}); q.focus(); }
$('users').addEventListener('click', e => {
  if (e.target.closest('#addUser')){
    if (chatUsers.length === 1) labelFirstUser(); // the earlier messages get the names the later ones will have
    const n = chatUsers.length; const u = {n, name: NAMES[n], history: [], busy: false}; chatUsers.push(u); pickUser(u); return; }
  const b = e.target.closest('[data-user]'); if (b) pickUser(chatUsers[+b.dataset.user]);
});
function labelFirstUser(){
  const u = chatUsers[0];
  thread.querySelectorAll('.msg.q').forEach(m => { if (!m.querySelector('.who')) m.insertAdjacentHTML('afterbegin', `<span class="who"><i class="kdot"></i>${esc(u.name)}</span>`); });
  thread.querySelectorAll('.msg.a').forEach(m => { if (!m.querySelector('.who')) m.prepend(div('who k1', `<i class="kdot"></i>to ${esc(u.name)}`)); });
}
function syncSend(){ send.disabled = !q.value.trim() || cur.busy; $('stop').hidden = !cur.busy; send.hidden = cur.busy; }
$('stop').addEventListener('click', () => cur.ctl?.abort());
$('allBtn').addEventListener('click', () => { const t = q.value.trim(); if (!t) { q.focus(); return; } chatUsers.forEach(u => ask(t, u)); });

async function ask(question, user = cur){
  if (user.busy) return;
  user.busy = true; user.ctl = new AbortController(); renderUsers(); syncSend();
  $('empty')?.remove();
  if (user === cur){ q.value = ''; grow(); }
  const qm = div('msg q k' + (user.n + 1)); qm.innerHTML = (chatUsers.length > 1 ? `<span class="who"><i class="kdot"></i>${esc(user.name)}</span>` : '') + esc(question); thread.appendChild(qm);
  const am = div('msg a'); if (chatUsers.length > 1) am.appendChild(div('who k' + (user.n + 1), `<i class="kdot"></i>to ${esc(user.name)}`));
  const body = div('', '<span class="state">Searching the index…</span>'); am.appendChild(body);
  thread.appendChild(am); toBottom();

  const st = {body, am, text: '', sources: [], citations: [], paced: pace !== 'live', user, sent: sw.context && sw.generate ? null : 0};
  try {
    const res = await fetch('/ask', {method: 'POST', headers: {'content-type': 'application/json'}, signal: user.ctl.signal,
      body: JSON.stringify({question, stream: sw.stream, switches: {vector: sw.vector, keyword: sw.keyword, context: sw.context, instructions: sw.instructions, generate: sw.generate},
        tools: sw.tools ? chatTools() : [],
        collection: AA.collection, history: AA.ctx.memory ? user.history : [], budget: AA.ctx.budget, reserve: AA.ctx.reserve, strategy: AA.ctx.strategy})});
    if (!res.ok) throw new Error(res.status === 422 ? 'That question could not be sent.' : res.status === 429 ? 'The model queue is full (see Load and queue). Try again in a moment.' : res.status === 404 ? 'That knowledge base no longer exists.' : 'Server error ' + res.status);
    st.question = question;
    st.rid = res.headers.get('x-request-id');
    if (st.rid){ am.dataset.rid = st.rid; chats.set(st.rid, st); }
    if (st.paced) body.innerHTML = '<span class="state">Following the request through the diagram…</span>';
    if (!sw.stream){
      if (!st.paced) body.innerHTML = '<span class="state">Streaming is off: waiting for the whole answer…</span>';
      const j = await res.json();
      st.text = j.answer || ''; st.sources = j.sources || []; st.citations = j.citations || []; if (j.sent != null) st.sent = j.sent;
      st.fetched = true; finishChat(st);
      return;
    }
    const reader = res.body.getReader(), dec = new TextDecoder();
    let buf = '';
    for (;;){
      const {value, done} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0){
        const block = buf.slice(0, i); buf = buf.slice(i + 2);
        const ev = (block.match(/^event: (.*)$/m) || [])[1];
        const data = JSON.parse((block.match(/^data: (.*)$/m) || [, 'null'])[1]);
        const live = !st.paced || pace === 'live';
        if (ev === 'sources'){ st.sources = data; if (live) body.innerHTML = '<span class="state">Writing…</span>'; }
        else if (ev === 'token'){ st.text += data; if (live) body.innerHTML = withCites(st.text, true, sentOf(st)); }
        else if (ev === 'done'){ st.citations = data.citations || []; if (data.sent != null) st.sent = data.sent; }
        else if (ev === 'error'){ throw new Error('The model stopped: ' + data); }
      }
      if (!st.paced || pace === 'live') toBottom();
    }
    st.fetched = true; finishChat(st);
  } catch (err){
    st.done = true;
    if (err.name === 'AbortError'){ body.innerHTML = (st.text ? withCites(st.text, false, sentOf(st)) : '') + '<span class="state"> Stopped.</span>'; }
    else body.innerHTML = `<span class="err">${esc(err.message || 'Could not reach the server.')}</span>`;
  } finally {
    user.busy = false; user.ctl = null; renderUsers(); syncSend(); toBottom(); if (user === cur) q.focus();
  }
}
AA.on(ev => { // the answer hit its length limit: say so under that message
  if (ev.node !== 'generate' || ev.state !== 'end' || ev.done_reason !== 'length') return;
  const st = chats.get(ev.rid); if (!st) return;
  const note = () => st.am.appendChild(div('state cap', `Stopped at the ${AA.ctx.reserve}-token answer limit (the room kept for the answer, set in Context window).`));
  st.done ? note() : setTimeout(note, 400);
});

// ---- sidebar routing ----------------------------------------------------------
const VIEWS = {pipeline: 'Pipeline', kb: 'Knowledge base', rag: 'Search types', mcp: 'Tools (MCP)', context: 'Context window',
  load: 'Load and queue', challenges: 'Challenges'};
function route(){
  // #/challenge/3 opens a challenge: views/challenges.js sets the lab up and says which view it plays in
  const ch = location.hash.match(/^#\/challenge\/(\d+)/);
  const v = ch ? (AA.challengeView?.(+ch[1]) || 'challenges') : (location.hash.match(/^#\/(\w+)/) || [])[1];
  const view = VIEWS[v] ? v : 'pipeline';
  document.querySelectorAll('.view').forEach(el => { el.hidden = el.dataset.view !== view; });
  document.querySelectorAll('[data-route]').forEach(a => a.toggleAttribute('aria-current', a.dataset.route === (ch ? 'challenges' : view)));
  document.title = 'pocketrag · ' + VIEWS[view];
  AA.emit({node: 'ui', state: 'view', view});
  if (view === 'pipeline'){ loadToolNames(); requestAnimationFrame(() => { layoutWires(); drawInfra(); drawCtx(); }); }
}
addEventListener('hashchange', route);
AA.route = route;

// ---- knowledge base picker + conversation memory in the chat -------------------
async function loadCollections(){
  try {
    const j = await fetch('/kb').then(r => r.json());
    AA.collections = j.collections;
    if (!j.collections.some(c => c.slug === AA.collection)) AA.collection = j.default;
    $('corpus').innerHTML = j.collections.map(c => `<option value="${esc(c.slug)}">${esc(c.name)} · ${c.chunks} chunks</option>`).join('');
    $('corpus').value = AA.collection;
    renderSugs(); renderRag();
    AA.emit({node: 'ui', state: 'collections'});
  } catch {}
}
AA.useCollection = slug => {
  AA.collection = slug; localStorage.setItem('aa.kb', slug);
  if ($('corpus').value !== slug) $('corpus').value = slug;
  renderSugs(); cmp = null; renderRag();
  AA.emit({node: 'ui', state: 'collection'});
};
AA.loadCollections = loadCollections;
$('corpus').addEventListener('change', e => AA.useCollection(e.target.value));
$('memory').checked = AA.ctx.memory;
$('memory').addEventListener('change', e => { AA.ctx.memory = e.target.checked; AA.saveCtx(); });
AA.newChat = () => {
  chatUsers.forEach(u => { u.history.length = 0; });
  thread.querySelectorAll('.msg').forEach(m => m.remove());
  AA.emit({node: 'ui', state: 'history'});
};
$('newchat').addEventListener('click', AA.newChat);
AA.on(ev => {
  if (ev.node === 'ui' && ev.state === 'ctx') $('memory').checked = AA.ctx.memory;
  if (ev.node === 'context' && ev.state === 'plan'){
    $('ctxmini').textContent = `~${ev.used.toLocaleString()} / ${ev.window.toLocaleString()} tokens${ev.parts.some(p => p.dropped) ? ' · some cut' : ''}`;
    $('ctxmini').title = 'Estimated prompt size for the last question, out of the context window. See Context window.';
  }
  if (ev.node === 'ingest' && ev.state === 'end') loadCollections();
});
AA.ask = question => ask(question);
// For the Challenges tab: read and preset the switches, the search type and the question box.
AA.getSwitches = () => ({...sw});
AA.setSwitches = changes => {
  for (const [k, v] of Object.entries(changes)) if (k in sw) sw[k] = !!v;
  localStorage.setItem('aa.switches', JSON.stringify(sw)); renderAll(); swSummary(); renderRag();
};
AA.setSearch = m => { setRag(m); renderRag(); };
AA.setQuestion = text => { q.value = text || ''; grow(); syncSend(); };

renderAll();
swSummary();
// The tab scripts (views/*.js) load after this file: route once they have all registered.
if (document.readyState === 'loading') addEventListener('DOMContentLoaded', route); else route();
// One-column layouts: jump between the diagram and the chat.
$('toChat').addEventListener('click', () => $('chat').scrollIntoView({behavior: reduce ? 'auto' : 'smooth', block: 'start'}));
$('toDia').addEventListener('click', () => dia.scrollIntoView({behavior: reduce ? 'auto' : 'smooth', block: 'start'}));
loadCollections();
loadToolNames();
renderUsers();
syncSend();
loadTopology();
setPace(pace);
connect();
setInterval(health, 30000);
