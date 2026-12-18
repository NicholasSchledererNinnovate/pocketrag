from pocketrag.attribution import Attributor, parse_passages
from pocketrag.embeddings import HashEmbedder

PROMPT = [
    {"role": "system", "content": "Answer from the passages."},
    {
        "role": "user",
        "content": "Context:\n\n[1] source: a.md | section: Cookies\n"
        "Declare cookie parameters with the Cookie class from fastapi.\n\n"
        "[2] source: b.md | section: Headers\nHeaders are read with the Header class.\n\n"
        "Question: how do I read a cookie?",
    },
]


def feed_all(a, pieces):
    out = []
    for p in pieces:
        out += a.feed(p)
    return out + a.finish()


def test_parse_passages():
    ps = parse_passages(PROMPT)
    assert [p.n for p in ps] == [1, 2]
    assert ps[0].section == "Cookies" and "Question" not in ps[1].text


def test_copy_cite_and_meaning_links():
    a = Attributor(parse_passages(PROMPT), HashEmbedder())
    links = feed_all(
        a,
        [
            "You",
            " declare",
            " cookie",
            " parameters",
            " with",
            " the",
            " Cookie",
            " class",
            " [1]",
            ".",
            " Done",
            " here",
            " now",
            ".",
        ],
    )
    kinds = {(link["kind"], link["n"]) for link in links}
    assert ("copy", 1) in kinds and ("cite", 1) in kinds
    meaning = [link for link in links if link["kind"] == "meaning"]
    assert meaning and len(meaning[0]["sims"]) == 2
    assert all(0 <= link["from"] <= link["to"] for link in links)


def test_no_embedder_still_links_copies():
    a = Attributor(parse_passages(PROMPT))
    links = feed_all(a, ["Headers", " are", " read", " with", " the", " Header", " class"])
    assert any(link["kind"] == "copy" and link["n"] == 2 for link in links)
    assert not any(link["kind"] == "meaning" for link in links)
