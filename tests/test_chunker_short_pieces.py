"""A piece shorter than ``min_chunk_chars`` joins a neighbor; no text is dropped.

Regression: pieces under the minimum were dropped. A diary entry lost its
closing "So to supper, prayers, and bed.", and a play lost every one-line
speech under its own speaker heading.
"""

from __future__ import annotations

from doc_kg.chunker import SentenceGroupChunker, TextChunker, VerseChunker


def _covered(text: str, chunks: list[dict]) -> str:
    """The non-space characters of *text* that no chunk's span covers."""
    mask = [False] * len(text)
    for c in chunks:
        assert text[c["char_start"] : c["char_end"]].split() == c["text"].split() or (
            c.get("content_type") == "verse"
        )
        for i in range(c["char_start"], c["char_end"]):
            mask[i] = True
    return "".join(ch for ch, m in zip(text, mask, strict=True) if not m and not ch.isspace())


ENTRY = (
    "Up betimes and to my office, where all the morning upon business of the navy. "
    "At noon dined at home with my wife, and after dinner by water to White Hall. "
    "So to supper, prayers, and bed."
)


def test_short_last_piece_joins_the_chunk_before_it():
    chunks = TextChunker(chunk_size=160, chunk_overlap=0).chunk(ENTRY)
    assert len(chunks) == 1
    assert chunks[0]["text"].endswith("So to supper, prayers, and bed.")
    assert _covered(ENTRY, chunks) == ""


def test_sentence_groups_keep_a_short_tail():
    chunks = SentenceGroupChunker(sentences_per_chunk=2).chunk(ENTRY)
    assert len(chunks) == 1
    assert _covered(ENTRY, chunks) == ""


PLAY = """# AGAMEMNON

## CHORUS

Hail, herald of the Greeks, new-come from war, and welcome to the house of Atreus.

## HERALD

All hail!

## CHORUS

Was thine heart wrung?

## HERALD

So that the tears brake forth, for joy, and ran down my cheeks as I came home at last.
"""


def test_one_line_speeches_join_the_chunk_before_them_across_headings():
    chunks = TextChunker(chunk_size=512, chunk_overlap=0).chunk(PLAY, file_path="play.md")
    assert len(chunks) == 2
    assert "## HERALD\n\nAll hail!" in chunks[0]["text"]
    assert "Was thine heart wrung?" in chunks[0]["text"]
    assert chunks[0]["section_title"] == "CHORUS"
    # Only the headings before the first chunk and the one between chunks
    # are outside every chunk.
    assert _covered(PLAY, chunks) == "#AGAMEMNON##CHORUS##HERALD"


def test_a_short_first_section_joins_the_next_chunk():
    text = "## PROLOGUE\n\nEnter.\n\n## ACT I\n\n" + ENTRY
    chunks = TextChunker(chunk_size=512).chunk(text, file_path="play.md")
    assert len(chunks) == 1
    assert chunks[0]["text"].startswith("Enter.")
    assert _covered(text, chunks).replace("##ACTI", "").replace("##PROLOGUE", "") == ""


def test_a_document_shorter_than_the_minimum_is_still_a_chunk():
    for chunker in (TextChunker(), SentenceGroupChunker()):
        chunks = chunker.chunk("A fast.", file_path="entry.md")
        assert [c["text"] for c in chunks] == ["A fast."]


def test_a_short_verse_window_joins_the_one_before_it():
    text = "1:1 In the beginning God created the heaven and the earth.\n1:2 Amen.\n"
    chunks = VerseChunker(verses_per_chunk=1, min_chunk_chars=30).chunk(text)
    assert len(chunks) == 1
    assert chunks[0]["text"].endswith("Amen.")
    assert chunks[0]["verse_end"] == 2
