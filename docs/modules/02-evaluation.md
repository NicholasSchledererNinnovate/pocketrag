# Module 2: Measuring quality

**Goal:** replace "it seems to work" with numbers you can compare between changes.

## Do it

```bash
./lab eval              # keyword vs dense vs hybrid
./lab eval --answers    # also generate and grade answers (takes a few minutes)
pocketrag eval --answers --judge-model gemma3:4b   # grade with a different model
```

Results land in `results/`. Copy the table into a new file in `experiments/`.

## The metrics

| Metric | Question it answers |
|---|---|
| hit@5 | Was any right document in the top 5? |
| recall@5 | What share of the right documents were in the top 5? |
| MRR | How high was the first right document? (1, 1/2, 1/3…) |
| nDCG@5 | Ranking quality with a discount for lower positions |
| abstention | On questions the docs can't answer, did it say "I don't know"? |
| citation rate | Did it cite at least one passage? |
| faithfulness | LLM judge: is every claim supported by the passages? |
| correctness | LLM judge: does it agree with the reference answer? |

Retrieval metrics are cheap and deterministic, so run them on every change. Answer metrics
need a model and are noisy; use them to compare, not as absolute truth.

## Exercises

1. **Chunk size sweep.** Run `POCKETRAG_CHUNK_WORDS=120`, `220`, `400`, each into its own
   `--db`, and record recall@5 and nDCG@5. Which wins, and why?
2. Add five of your own questions to `eval/questions.jsonl`, including one unanswerable one.
3. Grade with the same model and with a different one. Do the scores differ? That gap is
   self-preference bias.
