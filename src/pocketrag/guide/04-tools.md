# The tools the model can use

## How tool calling works

Tool calling lets the language model ask the app to do something it can't do well by itself, like
exact arithmetic or knowing today's date. Before answering, the model is shown each available
tool's name, description and input schema. It either starts answering or asks for one or more
tools by name, with arguments. The app runs them and adds each result to the conversation as a
"tool" message, and the model tries again, for up to three rounds. The model never runs code
itself: the app decides what actually runs.

## What MCP is

MCP, the Model Context Protocol, is an open standard for offering tools to AI models. An MCP
server lists its tools (tools/list) and runs them (tools/call), speaking JSON-RPC 2.0. pocketrag
includes a small MCP server written by hand, without the SDK, so the protocol stays readable: it
speaks newline-delimited JSON over stdin and stdout. The Tools tab starts it as its own process
and shows every message. Claude Desktop or any other MCP client can use it too, with the command
"python -m pocketrag.mcp_server".

## Choosing which tools the chat offers

In the Tools tab, tick or untick each tool. Only ticked tools are offered to the model in the
chat. The Tools switch on the diagram turns them all off at once. Fewer tools means a shorter
prompt and fewer wrong calls, so untick the ones you don't need.

## calculator

The calculator evaluates an arithmetic expression exactly, such as "37 * 91" or "sqrt(2) * 10".
It supports + - * / // % ** and the functions sqrt, abs, round, log, sin and cos, plus pi and e.
It parses the expression safely and never runs arbitrary code. Try: "What is 37 × 91?"

## get_time

get_time returns the current date and time in a time zone, such as "Australia/Sydney" or
"Asia/Tokyo". Without a time zone it uses the server's own (the POCKETRAG_TZ setting). The model
uses it whenever a question depends on today's date. Try: "What time is it in Tokyo?"

## get_weather

get_weather returns the current weather for a city. It is simulated: the numbers are made up but
always the same for the same city, so the lab works offline. Try: "What's the weather in Sydney?"

## Reminders: add_reminder, list_reminders, complete_reminder

The reminder tools remember things for you. add_reminder takes the text and a time written the
way people write it: "tomorrow 9am", "friday 3pm", "in 2 hours", "tonight" or "2026-12-24 14:00".
list_reminders lists the ones not done yet, soonest first, and marks overdue ones.
complete_reminder marks one as done by its id, such as r3. Try: "Remind me to send the report
tomorrow at 10am", then "What are my reminders?"

## Calendar: add_event, list_events, cancel_event

The calendar tools keep events. add_event takes a title, a start time (natural, like "thursday
2pm") and a length in minutes (60 by default), and warns if it overlaps another event.
list_events shows a stretch of days, starting "today" for 7 days unless asked otherwise.
cancel_event removes an event by its id, such as e2. Try: "Book a demo with Alex on Friday at 2pm
for 30 minutes", then "What's on this week?"

## Where reminders and events are kept

Reminders and events are saved in one small file, planner.json, next to the search index (on
the same Docker volume, so they survive restarts). Times are understood in the POCKETRAG_TZ time
zone. The Tools tab lists everything that has been saved. Nothing is sent anywhere: there are no
notifications, so a reminder is something you ask about, not an alarm.

## search_docs

search_docs searches the active knowledge base and returns the most relevant passages with their
file and section. It is offered in the Tools tab's simulator, where the model decides when to
search (a simple form of agentic RAG). It is not offered in the chat, because the chat already
retrieves passages before the model sees the question.

## Making your own tools

In the Tools tab you can define a custom tool: a name, a description, its arguments and a
response template such as "Order {order_id} ships on Tuesday." When the model calls it, the app
fills the {placeholders} with the arguments and returns the text. Nothing else is run, so custom
tools are safe to experiment with. They are saved next to the index and appear in the chat at
once.
