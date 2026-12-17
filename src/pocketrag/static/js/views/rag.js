// Search types tab: keyword, vector and hybrid search side by side, and a comparison on one question.
// The section's content is drawn by app.js (renderRag), which owns the search switches, so the
// choice here and the toggle on the Pipeline's row 5 always agree.
(() => {
  const root = document.querySelector('[data-view="rag"]');
  root.innerHTML = `
    <h1>Search types</h1>
    <p class="lede">Retrieval is the R in RAG: before the model writes anything, the app finds the passages most likely to
      answer the question. There are two basic ways to find them, by exact words and by meaning, and a third that combines
      both. Pick the one the chat uses, read what each is good at, then try all three on the same question.</p>
    <div class="ragsec" id="ragtype"></div>
    <p class="note" style="margin-top:18px"><a href="#/pipeline">Back to the Pipeline</a>: row 5 shows how the question is
      prepared for each search, row 6 the two searches, row 7 how their lists are fused.</p>`;
  AA.on(ev => { if (ev.node === 'ui' && ev.state === 'view' && ev.view === 'rag') AA.renderRag(); });
})();
