"""Tests for HadithChunker — one cited report per chunk, never split."""

import textwrap

from doc_kg.chunker import HadithChunker, TextChunker, VerseChunker, chunker_for

LONG_REPORT = " ".join(f"Sentence number {i} of a long narrative." for i in range(400))

COLLECTION = textwrap.dedent(f"""\
    # Sahih al-Bukhari

    **Muhammad ibn Isma'il al-Bukhari**

    ---

    ## Book 1: The Beginning of Revelation

    ### Chapter 1: How the revelation began

    And the saying of God: "We have revealed to you as We revealed to Noah and the prophets after him" [Quran 4:163].

    **Bukhari 1** (Book 1, Hadith 1). Narrated 'Umar ibn al-Khattab: I heard the Messenger of God say: "Deeds are only by intentions."

    **Bukhari 2** (Book 1, Hadith 2). Narrated 'A'isha: Al-Harith ibn Hisham asked the Messenger of God how the revelation came to him.

    *Yunus and Ma'mar corroborated him.*

    **Bukhari 7** (Book 1, Hadith 7). Narrated Abu Sufyan ibn Harb: {LONG_REPORT}

    ## Book 2: Faith

    ### Chapter 3: The matters of faith

    **Bukhari 9** (Book 2, Hadith 2). Narrated Abu Hurayra: The Prophet said: "Faith is sixty-odd branches."
    """)


def _reports(chunks):
    return [c for c in chunks if c.get("content_type") == "hadith"]


def test_detects_a_hadith_collection():
    assert HadithChunker.is_hadith_document(COLLECTION)


def test_does_not_detect_prose_or_verse():
    prose = (
        "# A Novel\n\nIt was a dark night.\n\n**Note 1** is not enough.\n\n"
        + "More prose.\n\n" * 40
    )
    verse = "## Genesis\n\n1:1 In the beginning.\n\n1:2 And the earth was without form.\n"
    assert not HadithChunker.is_hadith_document(prose)
    assert not HadithChunker.is_hadith_document(verse)
    assert not HadithChunker.is_hadith_document("")
    assert not VerseChunker.is_verse_document(COLLECTION)


def test_one_chunk_per_report_with_address():
    reports = _reports(HadithChunker().chunk(COLLECTION))
    assert [c["verse_start"] for c in reports] == [1, 2, 7, 9]
    assert all(c["verse_start"] == c["verse_end"] for c in reports)
    assert {c["book"] for c in reports} == {"Bukhari"}
    assert all(c["text"].startswith(f"**Bukhari {c['verse_start']}**") for c in reports)


def test_long_report_is_never_split():
    report = next(c for c in _reports(HadithChunker().chunk(COLLECTION)) if c["verse_start"] == 7)
    assert len(report["text"]) > 10_000
    assert report["text"].endswith("Sentence number 399 of a long narrative.")
    # The default chunker would have cut the same text into many pieces.
    assert len(TextChunker(chunk_size=512).chunk(COLLECTION)) > 20


def test_trailing_note_stays_with_its_report():
    report = next(c for c in _reports(HadithChunker().chunk(COLLECTION)) if c["verse_start"] == 2)
    assert report["text"].endswith("*Yunus and Ma'mar corroborated him.*")


def test_chapter_preface_is_its_own_chunk_without_address():
    chunks = HadithChunker().chunk(COLLECTION)
    preface = next(c for c in chunks if c["text"].startswith("And the saying of God"))
    assert preface.get("content_type") is None
    assert "verse_start" not in preface
    assert preface["section_title"] == "Chapter 1: How the revelation began"


def test_sections_and_offsets():
    chunks = HadithChunker().chunk(COLLECTION)
    for c in chunks:
        assert COLLECTION[c["char_start"] : c["char_end"]] == c["text"]
    by_number = {c["verse_start"]: c for c in _reports(chunks)}
    assert by_number[1]["section_title"] == "Chapter 1: How the revelation began"
    assert by_number[1]["section_level"] == 3
    assert by_number[9]["section_title"] == "Chapter 3: The matters of faith"
    starts = [c["char_start"] for c in chunks]
    assert starts == sorted(starts)


def test_short_front_matter_is_dropped_but_no_report_is():
    chunks = HadithChunker().chunk(COLLECTION)
    assert not any("Muhammad ibn Isma'il" in c["text"] for c in chunks)
    short = "## Book\n\n**Muslim 1** Short.\n\n**Muslim 2** Also short.\n\n**Muslim 3** Third.\n"
    assert [c["verse_start"] for c in HadithChunker().chunk(short)] == [1, 2, 3]


def test_factory_returns_hadith_chunker():
    assert isinstance(chunker_for("hadith"), HadithChunker)


def test_combined_lettered_and_ranged_numbers_are_each_one_report():
    numbers = ["271", "272, 273", "299, 300, 301", "402", "402b", "403", "5709-5712", "5713"]
    doc = "## Book\n\n" + "\n\n".join(
        f"**Bukhari {n}** (Book 1, Hadith 1). Narrated X: the text of report {n}." for n in numbers
    )
    chunks = HadithChunker().chunk(doc)
    assert [(c["verse_start"], c["verse_end"]) for c in chunks] == [
        (271, 271),
        (272, 273),
        (299, 301),
        (402, 402),
        (402, 402),
        (403, 403),
        (5709, 5712),
        (5713, 5713),
    ]
    assert {c["book"] for c in chunks} == {"Bukhari"}
    assert [c["text"].split("**")[1] for c in chunks] == [f"Bukhari {n}" for n in numbers]
    assert all(c["text"].count("**Bukhari") == 1 for c in chunks)
