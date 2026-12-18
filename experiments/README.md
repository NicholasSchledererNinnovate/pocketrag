# Experiments log

One file per experiment, numbered. Write it like a lab notebook: what you expected, what
happened, what you'll do next. Negative results count. Copy `TEMPLATE.md`.

| # | Experiment | Finding |
|---|---|---|
| 001 | [Offline retrieval baseline](001-offline-baseline.md) | BM25 alone reaches hit@5 0.941; paraphrases are what it misses |
| 002 | [Real embeddings](002-nomic-embeddings.md) | nomic-embed-text reaches hit@5 1.000; hybrid ties vector search on this corpus |
| 003 | [Vector RAG vs SQL](003-rag-vs-sql.md) | Designed and tested; the real-model run is still to do |
