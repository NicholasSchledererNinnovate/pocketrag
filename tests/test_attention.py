from test_workbench import client as make_client

from pocketrag.attention import _plain, segments


def test_segments_split_the_prompt_into_its_parts():
    msgs = [
        {"role": "system", "content": "Answer from the passages."},
        {
            "role": "user",
            "content": "Context:\n\n[1] source: a.md | section: A\nalpha\n\n"
            "[2] source: b.md | section: B\nbeta\n\nQuestion: why?",
        },
    ]
    text = "<s>" + msgs[0]["content"] + "</s><u>" + msgs[1]["content"] + "</u><a>"
    answer_at = len(text)
    text += "Because [1]."
    spans = segments(text, msgs, answer_at)
    kind_at = {}
    for a, b, kind, n in spans:
        kind_at[text[a:b].strip()[:12]] = (kind, n)
    assert kind_at["Answer from "] == ("system", 0)
    assert kind_at["[1] source: "] == ("passage", 1)
    assert kind_at["[2] source: "] == ("passage", 2)
    assert kind_at["Question: wh"] == ("question", 0)
    assert kind_at["Because [1]."] == ("answer", 0)


def test_tool_calls_become_plain_text():
    msgs = _plain(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "calculator", "arguments": {"x": 1}}}],
            },
            {"role": "tool", "content": "3367", "tool_name": "calculator"},
        ]
    )
    assert msgs[0]["content"].startswith("[calls calculator(")
    assert msgs[1] == {"role": "tool", "content": "3367"}


def test_attention_endpoint_reports_a_missing_answer(retriever, tmp_path):
    r = make_client(retriever, tmp_path).get("/attention/nope").json()
    assert r["state"] in {"missing", "unavailable"}
