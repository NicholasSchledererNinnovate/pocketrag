# Questions and troubleshooting

## Why did it say it doesn't know?

pocketrag is told to answer only from the retrieved passages and to say so when they don't cover
the question. Check which knowledge base is selected at the top of the chat: a question about
FastAPI needs the FastAPI docs collection, and a question about pocketrag needs the guide. Then
open row 6 or 7 to see which passages were found. If the right passage is missing, try other
words, or switch between vector, keyword and hybrid search in row 5.

## Why is the first answer slow?

The first question after a restart loads the chat model into memory, which can take 10 to 30
seconds. Later answers start in well under a second. The attention panel's first use also
downloads the small attention model (about 1.2 GB) once.

## How do I ask about my own documents?

Create a collection in the Knowledge base tab, drop your files in, and choose that collection in
the chat's menu. Answers then cite your files. See "Adding your own documents" in the usage
guide.

## How much memory does it need?

About 2.5 GB for the default chat model, 0.3 GB for embeddings and 0.5 GB for the app, plus about
3 GB while the attention model re-reads an answer. 16 GB is comfortable; 8 GB works with the
small model and attention off. The installer checks this and warns before installing.

## Can several people use it at once?

Yes. Each person in the chat has their own memory, and all questions share one model through the
queue. The model writes two answers at a time by default; others wait their turn. The Load and
queue tab shows the trade-off between more slots (more throughput) and slower answers each.

## Is anything sent to the cloud?

No. The models run in Ollama on your machine, the index is a local SQLite file, and the tools,
reminders and calendar are local too. The weather tool is simulated. The only downloads are the
models themselves.

## How do I change the model?

Set POCKETRAG_CHAT_MODEL in .env to any Ollama model tag, pull it with "./lab setup" or "ollama
pull", and restart. Instruct (non-thinking) models answer fastest; very small models cite less
reliably.

## What does "queue full" mean?

Too many questions are waiting for the model at once (24 by default). Wait a moment and ask
again, or raise the limit in the Load and queue tab.

## Why do the attention colours differ from the citations?

Citations come from the answer model (qwen3 4B) and show what it chose to credit. The attention
panel comes from a smaller model re-reading the same text, and shows what each word looked at
while being written. They usually agree on the important passage but measure different things.
