import pytest

from pocketrag.chunking import chunk_document

MD = """# Guide { #guide }

Intro paragraph.

## Install { #install }

Run the installer.

```python
# not a heading
print("hi")
```

{* ../../docs_src/example.py hl[1] *}

### Options

Set the flag.
"""


def test_heading_path_and_anchor_stripping():
    chunks = chunk_document("g.md", MD)
    headings = [c.heading for c in chunks]
    assert headings == ["Guide", "Guide > Install", "Guide > Install > Options"]


def test_code_fence_hash_is_not_a_heading_and_includes_dropped():
    install = chunk_document("g.md", MD)[1]
    assert "# not a heading" in install.text
    assert "docs_src" not in install.text


def test_long_paragraph_is_windowed_with_overlap():
    words = [f"w{i}" for i in range(100)]
    chunks = chunk_document("x.txt", " ".join(words), size=40, overlap=10)
    assert all(len(c.text.split()) <= 40 for c in chunks)
    assert chunks[0].text.split()[-10:] == chunks[1].text.split()[:10]
    covered = {w for c in chunks for w in c.text.split()}
    assert covered == set(words)


def test_paragraphs_are_packed_and_ids_are_stable():
    text = "\n\n".join(f"para {i} " + "word " * 15 for i in range(6))
    chunks = chunk_document("p.md", text, size=40, overlap=5)
    assert len(chunks) > 1
    assert [c.id for c in chunks] == [f"p.md#{i}" for i in range(len(chunks))]
    assert chunks[0].indexed_text() == chunks[0].text  # no heading -> no prefix


def test_overlap_must_be_smaller_than_size():
    with pytest.raises(ValueError):
        chunk_document("x", "a b c", size=10, overlap=10)
