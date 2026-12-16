# What pocketrag is

## pocketrag in one paragraph

pocketrag is a fully local retrieval-augmented generation (RAG) system that you can watch work.
You ask a question in the chat, and the Pipeline view shows every step: the search, the ranking,
the prompt, the tools, each generated token, and the model's real attention. Everything runs on
your own machine or home server. Ollama serves the models, one SQLite file per collection holds
the search index, and there are no cloud APIs and no API keys.

## What the project is for

pocketrag was built as a learning lab and a portfolio project. It has two goals.

- **To make RAG visible.** Most RAG demos show a question and an answer. pocketrag shows what
  happens between them, with real timings, so you can see why an answer came out the way it did.
- **To be a solid, measured baseline.** It has hybrid search, cited answers, an evaluation
  harness and a load tester. Any fancier version, such as reranking or agentic RAG, has to beat
  it on the numbers.

## What RAG means

Retrieval-augmented generation means the language model answers from documents you give it,
not only from what it memorised in training. A RAG system works in two stages. First it
retrieves: it searches your documents for the passages most likely to answer the question. Then
it generates: it puts those passages into the prompt and asks the model to answer from them and
cite them. If the passages don't cover the question, a good RAG system says it doesn't know.

## What it can do

- Hybrid search: keyword search (BM25) and vector search (embeddings), merged by reciprocal
  rank fusion.
- Cited answers: every claim points at a numbered passage, and "I don't know" when nothing fits.
- A live pipeline diagram with twelve steps, each with a definition, its job and its timing.
- Token-by-token attribution: for each word of the answer, how sure the model was and which
  passage it came from.
- Real attention: a small model re-reads the prompt and answer so you can hover a word and see
  what it looked at.
- Tools over MCP: a calculator, a clock, simulated weather, reminders, a calendar and your own.
- Several people chatting at once, each with their own memory, behind one shared model queue.
- Knowledge bases: upload your own documents into collections and search them.

## The knowledge bases it ships with

pocketrag starts with two collections. The **pocketrag guide**, which you are reading now,
explains the project, how to use it and what every step of the pipeline does; it is the default.
The **FastAPI docs** are a bundled sample corpus used by the evaluation, with 38 test questions.
Switch between them with the menu at the top of the chat, or add your own in the Knowledge base
tab.

## Who built it and how

pocketrag was built by Nick as a hands-on AI engineering project, with Claude as a pair
programmer. It is written in Python (FastAPI) with a plain HTML, CSS and JavaScript front end
and no build step. The code is organised so each part of the pipeline lives in one module, and
each step in the diagram names the function that does it.
