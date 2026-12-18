# How to use pocketrag

## Asking your first question

Type a question in the chat box on the right and press Send (or Enter). The answer streams in
word by word with numbered citations like [1] and [2]. Under the answer, "sources" lists the
passages it was given; starred ones were cited. Click a citation to trace that passage back
through every step that found it. Good first questions: "Explain the fusion step", "What does
the Generate node do?" or "How do I add my own documents?".

## The Pipeline view

The Pipeline view is the main screen. It is a grid of twelve rows, one per step, from indexing
(rows 1 to 3) to delivering the answer (row 12). While a question runs, each step lights up and
shows its real time in milliseconds. Steps side by side happen at the same time: the left lane
is vector search (meaning), the right lane is keyword search (exact words). Click a row's name
to open it and see what that step did for your question, including its definition, its job and
the source file and function that does it.

## Playback: Live, Slow and Step

The Playback buttons at the top control how the diagram replays a question. Live shows events as
they happen, which is too fast to follow for most steps. Slow spaces them out so you can watch
the flow. Step pauses after each step until you click. "Replay last question" plays the last
request again without asking the model again.

## Switches: turning steps off

Many steps have a switch. Turning one off shows what that step contributes. Vector search off:
only keyword search runs. Keyword search off: only vector search runs. Passages off: the model
answers from memory. Instructions off: no rule to cite, so citations disappear. Language model
off: you get the sources only. Streaming off: the answer arrives in one piece. Tools off: no
calculator, clock or planner.

## The sidebar tabs

- **Pipeline**: follow one question through every step.
- **Knowledge base**: your collections of documents. Create one, upload Markdown, text or PDF
  files, index them, and look at the chunks each file was split into.
- **Search types**: keyword, vector and hybrid search side by side. Choose which one the chat
  uses, read what each stores and misses, and compare all three on one question.
- **Tools (MCP)**: the tools the model can call, a simulator that runs the tool loop step by
  step through a real MCP server, your own custom tools, and your reminders and calendar.
- **Context window**: what fills the model's prompt, measured in tokens, and what gets cut
  when it doesn't fit. Change the window size and the cutting strategy here.
- **Load and queue**: send several simulated users at once and watch the model queue, the
  waiting times and the throughput.

## Memory, users and new chats

Under the chat box, the Memory checkbox decides whether earlier turns are sent with each new
question, so follow-ups like "can I make it optional?" know what "it" is. The token count shows
how full the context window is. "+ person" adds another user to the chat; each person has their
own memory, which shows how one model serves many people. "New chat" clears the conversation.

## Choosing a knowledge base

The menu at the top right of the chat chooses which collection questions are answered from:
the pocketrag guide (this one), the bundled FastAPI docs, or any collection you created. Each
collection has its own index, so an answer can only cite passages from the one you chose.

## Adding your own documents

Open the Knowledge base tab, type a name in "New collection name" and press Create. Then drag
Markdown, plain text or PDF files (up to 10 MB each) onto the drop area: each one is uploaded,
chunked and embedded straight away. "Rebuild index" redoes the whole collection. Then choose the
collection in the chat's menu and ask about it, or try "Search this collection" to see which
passages a query finds.
Documents with clear headings work best, because each chunk keeps its heading path.

## Show where it runs

The "Show where it runs" checkbox adds the infrastructure to the diagram: which parts run in
the browser, which in the API's Docker container, and which in Ollama on the GPU, and how they
reach each other (Tailscale, HTTP, the host gateway).

## The Trace tab and the console

The Trace tab next to Chat lists every step of the question on screen, with the time it
happened; click a step to jump to its box on the diagram. Clicking a citation in an answer shows
that passage's lineage here: its rank in vector search, in keyword search and after fusion. A simpler page, the console, is at /console: a plain question box and a phase
trace, handy for quick tests.

## Using reminders and the calendar

Ask in plain language: "Remind me to call Sam tomorrow at 9am", "What's on my calendar this
week?", "Book a demo with Alex on Friday at 2pm for 30 minutes" or "Mark reminder r1 as done".
The model calls the planner tools and the Tools tab shows what was saved. Times use the
server's time zone (the POCKETRAG_TZ setting).
