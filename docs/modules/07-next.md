# Module 7 and beyond: planned

Each new module follows the same shape: goal, concepts, do it, what you should see,
exercises, interview talking points. Results go in `experiments/`.

- **Reranking:** add a cross-encoder stage and measure the nDCG lift against its latency.
- **Agentic RAG:** give the model a `search` tool it may call several times, with query
  rewriting; compare quality, tokens and latency against the fixed pipeline.
- **Evals as CI gates:** fail a pull request if recall@5 drops by more than 2 points.
- **Observability:** OpenTelemetry traces across retrieval and generation; Prometheus metrics.
- **Serving engines:** the Module 6 load test against vLLM or llama.cpp server on a rented GPU.
- **Fine-tuning:** a small LoRA on question-answer pairs, judged by the same eval set.
