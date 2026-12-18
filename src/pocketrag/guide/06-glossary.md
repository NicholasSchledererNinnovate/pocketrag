# Glossary

## Attention and the attention sink

Attention is how a transformer model decides, for each token it writes, how much to draw on
every earlier token. Each layer and head has its own pattern. The attention sink is the very
first token, which takes a large share of attention in almost every layer and carries no
meaning; pocketrag reports it separately and spreads the rest to 100%.

## BM25

BM25 is the classic keyword ranking formula. A passage scores higher when it contains more of
the query's words, when those words are rare across the collection, and when the passage is not
overly long. pocketrag uses SQLite FTS5's built-in BM25.

## Chunk

A chunk is a passage of a document, about 220 words in pocketrag, that is indexed and retrieved
as one unit. Chunks keep their heading path so they make sense alone.

## Context window

The context window is the most text, in tokens, that a model can read at once: instructions,
passages, earlier turns, the question and the answer together. pocketrag asks Ollama for an
8,192-token window by default and cuts the prompt to fit.

## Cosine similarity

Cosine similarity measures how closely two embeddings point in the same direction, from -1 to 1.
Vector search ranks passages by their cosine similarity to the question.

## Embedding

An embedding is a list of numbers (768 for nomic-embed-text) that represents the meaning of a
piece of text. Texts with similar meanings have embeddings that point the same way.

## Hallucination and abstention

A hallucination is a confident answer that is not supported by the sources. Abstention is the
model saying it doesn't know when the passages don't cover the question; pocketrag's
instructions ask for it, and the evaluation measures how often it happens on unanswerable
questions.

## Hybrid search

Hybrid search runs keyword search and vector search on the same question and merges the two
result lists, here with reciprocal rank fusion.

## Log probability (logprob)

A log probability is how likely the model thought a token was, on a log scale. pocketrag turns it
into a confidence for every token of the answer and shows the alternatives the model considered.

## MCP (Model Context Protocol)

MCP is an open protocol for offering tools and data to AI models: a server lists tools and runs
them over JSON-RPC. See the tools guide.

## Ollama

Ollama is a program that downloads and runs open language models locally and serves them over an
HTTP API. pocketrag uses it for the chat model and the embedding model.

## RAG (retrieval-augmented generation)

RAG means retrieving relevant passages from your documents and giving them to a language model
so it answers from them, with citations, instead of from memory alone.

## Reciprocal rank fusion (RRF)

RRF merges ranked lists by giving each item 1 / (c + rank) points per list, with c = 60, and
sorting by the total. It needs only ranks, not scores.

## Server-Sent Events (SSE)

SSE is a simple way for a web server to push a stream of events to the browser over one HTTP
response. pocketrag uses it to stream answers and to light up the live diagram.

## Token

A token is the unit a language model reads and writes: a word or a piece of one. "Tokenise" in
the keyword index means something else: splitting text into whole words for search.

## Top k

Top k is how many passages are kept after ranking and put in the prompt: 5 by default in
pocketrag.

## Vector search (dense retrieval)

Vector search finds passages whose embeddings are closest to the question's embedding. It is
called dense because every passage is a full list of numbers, unlike the sparse word counts of
keyword search.
