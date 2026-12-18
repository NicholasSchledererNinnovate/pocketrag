# The pipeline steps, one by one

Every box (node) in the Pipeline view is explained here. Rows 1 to 3 happen once, when
documents are indexed. Rows 4 to 12 happen for every question. Each section names the row the
step sits in and the code that does it.

## Source step (row 1, Collect)

The Source step is the set of documents the system is allowed to answer from: every Markdown,
text or PDF file in the chosen collection. For the built-in FastAPI docs this is a folder the
API container reads through a read-only mount; for your own collections it is the files you
uploaded. Indexing is incremental: each file's content is hashed, so only new or changed files
go through the rest of the pipeline and deleted files are dropped from the index. Code:
loaders.py, iter_documents().

## Extract step (row 2, Prepare)

The Extract step turns each file into plain text, so every later step works on the same kind of
input. Markdown and text files are read as they are. PDFs have their text layer pulled out page
by page; a scanned PDF with no text layer yields nothing, because there is no OCR. Code:
loaders.py, _read_pdf().

## Chunk step (row 2, Prepare)

The Chunk step splits each document into passages (chunks) of about 220 words, with 40 words of
overlap. Search returns passages, not whole files, so each chunk has to make sense on its own.
The chunker splits on headings first, so a chunk never straddles two topics, then packs
paragraphs up to the size limit. Each chunk carries its heading path, such as "Request Files >
UploadFile". Smaller chunks give sharper matches but less context per passage. Code:
chunking.py, chunk_document().

## Embed step (row 3, Index, vector lane)

The Embed step turns each chunk into an embedding: a list of 768 numbers that captures what the
passage means. It sends the chunks to the nomic-embed-text model in Ollama, which runs on the
GPU, outside the container. Passages about similar ideas get similar numbers even when they use
different words. This is the slow part of indexing. Code: embeddings.py,
OllamaEmbedder.embed_documents().

## Vector table step (row 3, Index, vector lane)

The Vector table stores each chunk's 768 numbers in a SQLite table, in the same file as the
chunk text, so vector search can compare them with a question's numbers later. The file lives on
a Docker volume, so it survives restarts. There is no separate vector database: exact search
over 100,000 chunks with numpy takes a few milliseconds. Code: store.py,
VectorStore.replace_document().

## Tokenise step (row 3, Index, keyword lane)

The Tokenise step splits text into the words a keyword index looks up. SQLite FTS5 lower-cases
the text, splits it on spaces and punctuation, and trims word endings (Porter stemming), so
"Cookies" and "cookie" become the same term. No model is involved. This is a different meaning
of "token" from the model's tokens, which are word pieces. Code: store.py, chunks_fts.

## Keyword index step (row 3, Index, keyword lane)

The Keyword index is an inverted index: for every word, the list of passages it appears in and
how often. Keyword search (BM25) reads it. It is built with SQLite FTS5 in the same file as the
vectors, so one file holds the whole index for a collection. Code: store.py,
VectorStore.keyword_search().

## Chat step (row 4, Ask)

The Chat step is whoever asks: this page, the console, curl or another program. It sends the
question to the API over HTTP, together with the chosen collection, the switches, the tools that
are ticked and, with memory on, the user's earlier turns. It then reads the answer back as a
stream of Server-Sent Events. Code: static/js/app.js, ask().

## API step (row 4, Ask)

The API step is the web server that runs the pipeline: FastAPI, in a Docker container. It checks
the request, runs retrieval, builds the prompt, waits for a model slot, runs any tools, calls the
model and streams the answer back. Every step reports its start and end to an event bus, which
is what lights up the diagram live. Code: api/answers.py, ask().

## Embed query step (row 5, Encode, vector lane)

The Embed query step turns the question into the same kind of 768 numbers as the passages, using
the same embedding model, so the question can be compared with every passage by meaning rather
than wording. It is one call to Ollama, usually 20 to 50 ms. Switch vector search off and this
step is skipped. Code: embeddings.py, embed_query().

## Pick the words step (row 5, Encode, keyword lane)

The Pick the words step prepares the question for keyword search. The question is lower-cased
and split into words, and each word becomes a term in an OR query, such as "cookie" OR "read".
No model is involved, so it takes microseconds. Code: store.py, fts_query().

Open row 5 to see both lanes side by side: the vector panel shows the question's numbers, the
keyword panel the words and the query sent to the index, and the hybrid panel how the two ranked
lists are fused. Common words such as "how" or "the" are dimmed: they are still searched, but
BM25 gives them little weight. To compare keyword, vector and hybrid search on one question,
follow "Compare search types" to the Search types tab.

## Vector search step (row 6, Search)

Vector search finds the passages whose numbers point the same way as the question's, measured by
cosine similarity. It keeps the top 30 candidates. It catches passages that mean the same thing
in different words, like "my React app is blocked" and "CORS". Its weakness is exact rare names,
which can blur into similar-looking ones. Code: store.py, dense_search().

## Keyword search step (row 6, Search)

Keyword search ranks passages with BM25: a passage scores higher when it contains more of the
question's words, and rare words count more than common ones. It keeps the top 30 candidates.
It catches exact names such as a function or parameter that meaning-based search can miss. Its
weakness is different wording for the same idea. Code: store.py, keyword_search().

## Fusion step (row 7, Rank)

The Fusion step merges the vector and keyword result lists with reciprocal rank fusion (RRF).
Each passage scores 1 / (60 + rank) in each list it appears in, and the scores are added.
Passages near the top of both lists win. RRF uses only ranks, so cosine scores and BM25 scores
never have to be compared directly. The top k passages (5 by default) go on to the prompt. With
one search switched off, fusion just passes that list through. Code: retrieval.py,
reciprocal_rank_fusion().

## Earlier turns step (row 8, Assemble)

The Earlier turns step adds this user's previous questions and answers to the prompt when memory
is on, so a follow-up like "can I make it optional?" knows what "it" is. Each person in the chat
has their own memory. Earlier turns are the first thing cut when the prompt doesn't fit. Code:
api/answers.py, history.

## Final prompt step (row 8, Assemble)

The Final prompt step builds the text the model actually reads: a fixed instruction (answer only
from the passages and cite them as [n]; say you don't know if they don't cover it), the numbered
passages with their file and section, the earlier turns, and the question. Switch the passages
off and the model answers from memory; switch the instructions off and the citations disappear.
Code: pipeline.py, build_messages().

## Window budget step (row 8, Assemble)

The Window budget step makes sure the prompt fits in the model's context window. It estimates
each part in tokens, keeps room for the answer, and when the total is too big it cuts by the
chosen strategy: drop the oldest turns, drop the lowest-ranked passages, or cut nothing and let
the model truncate. The Context window tab shows the budget as a bar. Code: context.py,
fit_context().

## Queue step (row 9, Wait)

The Queue step is a line in front of the model. The model can only write a few answers at once
(its slots); other questions wait here, first come first served, and are turned away with a
"queue full" message if the line is too long. With one user it takes under a millisecond. The
Load and queue tab sends many simulated users to show waiting times grow. Code: modelqueue.py,
ModelQueue.slot().

## Tools step (row 10, Act)

The Tools step lets the model ask the app to run a function before it answers, such as the
calculator, the clock, the weather, reminders or the calendar. The model is shown each ticked
tool's name, description and inputs. If it asks for one, the app runs it and adds the result to
the conversation as a "tool" message; this can repeat for up to three rounds. Then the model
writes its answer. Code: tools.py, call_rounds().

## Generate step (row 11, Write)

The Generate step is the language model writing the answer one token (word piece) at a time. By
default it is qwen3 4B instruct in Ollama, on the GPU. For each token pocketrag also records the
model's confidence and its top alternatives (log probabilities), and links the token to the
passage it cites, copies from or is closest to in meaning. Open row 11 to see this, plus the
attention heat map. Code: llm.py, OllamaChat.stream_detailed().

## Attention panel (row 11, Write)

The Attention panel shows real attention weights. Ollama does not expose them, so after each
answer a smaller model from the same family (Qwen3 0.6B) re-reads the exact prompt and answer
on the CPU, and forward hooks record what every answer token attended to, in every layer. Hover
a word to see which earlier words it looked at. The first token always takes a large share (the
attention sink), so it is reported separately. Code: attention.py.

## Answer step (row 12, Deliver)

The Answer step is the finished reply, streamed back to the chat token by token, with [n]
citations pointing at passages. The citations are checked against the passages that were really
sent, and only those are starred in the sources list. Click a citation to trace that passage back
through every step. Code: pipeline.py, cited_indices().
