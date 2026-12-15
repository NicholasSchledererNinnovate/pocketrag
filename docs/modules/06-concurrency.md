# Module 6: Many users, one model

**Goal:** see what happens when several people use the same model server at once, and
learn how real providers serve thousands of users from shared model instances.

## The concepts

A model server loads the weights into memory **once**. Every request shares those weights;
what each request needs of its own is its **KV cache**, the attention state for its tokens.

- **Sequential (parallel = 1):** requests queue. Each user gets full speed, but the tenth
  user waits for the nine before them.
- **Batching:** the server runs several requests through the model in the same forward pass.
  Generating a token is limited mostly by memory bandwidth (reading the weights), so adding
  a few more sequences to the same pass costs little. Total throughput goes up a lot; each
  user's speed drops a little.
- **Continuous batching** (vLLM, TGI, SGLang): requests join and leave the batch at every
  step instead of waiting for a batch to finish. **PagedAttention** (vLLM) stores KV caches
  in fixed-size pages, so memory isn't wasted and more users fit.
- Large providers go further: many replicas behind a load balancer, models split across GPUs
  (tensor/pipeline parallelism), prefix caching for shared system prompts, and rate limits.
  Your request to a hosted model is almost always batched with other people's.

Ollama has a simpler version of this, controlled by `OLLAMA_NUM_PARALLEL` (how many requests
one loaded model handles at once). Each parallel slot reserves context memory, so higher
values cost RAM.

## Do it

```bash
# 1. Sequential baseline
launchctl setenv OLLAMA_NUM_PARALLEL 1     # Mac app; then quit and reopen Ollama
#   (Linux / manual: OLLAMA_NUM_PARALLEL=1 ollama serve)
./lab load ollama --levels 1,2,4,8 --requests 16 --label parallel1

# 2. Parallel slots
launchctl setenv OLLAMA_NUM_PARALLEL 4     # restart Ollama again
./lab load ollama --levels 1,2,4,8 --requests 16 --label parallel4

# 3. Whole stack: retrieval + API + model
./lab up            # in another terminal
./lab load api --levels 1,4 --requests 8 --label api
```

Tables are saved in `results/loadtest_*.md`.

## How to read the table

| Column | Meaning |
|---|---|
| server tok/s | Total tokens generated per second across everyone: **throughput** |
| per-user tok/s | How fast one person's answer streams: **experience** |
| TTFT p50 / p95 | Time to first token, typical and worst-case: **responsiveness** |

Expect with `parallel1`: server tok/s flat as users grow, TTFT p95 climbing steeply (queueing).
Expect with `parallel4`: server tok/s rising up to 4 users, per-user tok/s dropping a bit,
TTFT p95 much lower. If the two runs look the same, check `~/.ollama/logs/server.log`: some
model architectures and Ollama's newer MLX engine on Macs have been reported to run requests
one at a time regardless of the setting.

## Exercises

1. Plot server tok/s and TTFT p95 against users for both runs. Where is the knee?
2. Run 16 users with parallel 4. Watch memory in Activity Monitor. What would you change
   to serve 50 users? (More replicas? A smaller model? vLLM on a GPU box?)
3. Write it up in `experiments/` with the hardware, settings and tables.
