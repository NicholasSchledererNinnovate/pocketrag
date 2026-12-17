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


def test_packed_view_has_one_row_per_answer_token():
    import gzip
    import json

    import numpy as np

    from pocketrag.attention import AttentionStore

    # 4 tokens: system, passage 1, answer, answer. 2 layers; rows for the 2 answer tokens.
    att = np.zeros((2, 2, 4), dtype=np.float16)
    att[:, 0, :3] = [0.5, 0.1, 0.4]  # first answer token: sink, system, passage
    att[:, 1, :4] = [0.4, 0.0, 0.3, 0.3]
    item = {
        "attn": att,
        "first": 2,
        "tokens": [
            {"t": "s", "k": "system", "n": 0},
            {"t": "p", "k": "passage", "n": 1},
            {"t": "A", "k": "answer", "n": 0},
            {"t": "B", "k": "answer", "n": 0},
        ],
    }
    AttentionStore._pack_all(item)
    assert "attn" not in item and item["layers"] == 2
    view = json.loads(gzip.decompress(item["views"]["avg"]))
    assert view["parts"] == ["system", "passage:1", "answer"]
    assert len(view["heat"]) == 2
    assert len(view["heat"][0]) == 3  # a row stops at its own token
    assert view["sink"][0] == 0.5
    assert abs(sum(view["share"][1]) - 1) < 1e-3
    assert view["heat"][0][2] == 0  # its own token is left out of the colour scale
    assert view["heat"][1][2] == 255  # the passage is row B's strongest other word
