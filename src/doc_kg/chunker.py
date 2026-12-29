#!/usr/bin/env python3
"""
chunker.py

TextChunker — semantic text segmentation for DocKG.

This is the DocKG equivalent of CodeKG's AST visitor (visitor.py).
Instead of walking a syntax tree, it splits natural-language text into
semantically coherent chunks using a two-phase approach:

Phase 1 — Structure parsing (Markdown):
  - Detect ATX headings (# / ## / …) and build a section hierarchy.
  - Each section boundary is a hard split point.

Phase 2 — Semantic chunking within each section (diary-transformer style):
  - Split text into sentences using lightweight regex.
  - If an embedder is provided: embed sentences in batch, compute cosine
    similarities between consecutive sentences, and split when similarity
    drops below *similarity_threshold* (topic boundary detection).
  - If no embedder: fall back to fixed-size character chunking with overlap.
  - Respect a *chunk_size* cap so that no single chunk overwhelms the
    embedding model's context window.

Output is a list of chunk dicts consumed by ``parse_corpus`` in dockg.py:

    {
        "text":           str,       # chunk text
        "section_title":  str|None,  # heading text of the enclosing section
        "section_level":  int|None,  # heading level (1–6), or None
        "char_start":     int,       # byte offset in source file
        "char_end":       int,
        "references":     list[str], # hrefs extracted from this chunk
    }

Author: Eric G. Suchanek, PhD
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from doc_kg.index import Embedder


# ---------------------------------------------------------------------------
# Sentence splitting
# ---------------------------------------------------------------------------

# Sentence-ending punctuation followed by whitespace + capital letter or EOL.
# This is intentionally simple — good enough for prose, no NLTK dependency.
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"\'\(\[])")

# Markdown ATX heading pattern
_HEADING = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)

# Verse reference anchor: chapter:verse at the start of a line (e.g. "1:1 ", "12:31 ")
_VERSE_REF = re.compile(r"^(\d+):(\d+)\s", re.MULTILINE)

# Hadith citation anchor: a bold "<Collection> <number>" opening a paragraph,
# e.g. "**Bukhari 1** (Book 1, Hadith 1). Narrated 'Umar ibn al-Khattab: ..."
# Editions also number a report "402b", join reports that share a text as
# "272, 273", and give a run as "5709-5712"; group 3 holds what follows the
# first number.
_HADITH_REF = re.compile(
    r"^\*\*([A-Z][^*\n]{0,60}?)[ \t]+(\d+)[a-z]?((?:[ \t]*[,\u2013-][ \t]*\d+[a-z]?)*)\*\*",
    re.MULTILINE,
)

# Inline hyperlink [text](href)
_LINK = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")

# Reference-style link definitions [label]: href
_REF_LINK = re.compile(r"^\[[^\]]+\]:\s+(\S+)", re.MULTILINE)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class TextChunker:
    """
    Semantic text chunker for Markdown and plain-text documents.

    :param chunk_size: Approximate maximum characters per chunk.
    :param chunk_overlap: Character overlap when a chunk exceeds *chunk_size*
                          and must be split mechanically.
    :param similarity_threshold: Cosine similarity below which a new semantic
                                 chunk is started.  Ignored when no embedder
                                 is provided.
    :param embedder: Optional :class:`~doc_kg.index.Embedder` for semantic
                     boundary detection.
    :param min_chunk_chars: A piece shorter than this joins its neighbor
                            instead of being a chunk of its own; no text is
                            dropped.
    """

    def __init__(
        self,
        *,
        chunk_size: int = 512,
        chunk_overlap: int = 64,
        similarity_threshold: float = 0.75,
        embedder: Embedder | None = None,
        min_chunk_chars: int = 50,
    ) -> None:
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.similarity_threshold = similarity_threshold
        self.embedder = embedder
        self.min_chunk_chars = min_chunk_chars

    def chunk(self, text: str, *, file_path: str = "") -> list[dict]:
        """Chunk *text* into semantically coherent segments.

        :param text: Raw document text.
        :param file_path: Corpus-relative path (used for plain-text detection).
        :return: List of chunk dicts (see module docstring for schema).
        """
        ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else ""
        if ext in ("md", "markdown", "pdf"):
            return self._chunk_markdown(text)
        return self._chunk_plain(text)

    # ------------------------------------------------------------------
    # Markdown chunking
    # ------------------------------------------------------------------

    def _chunk_markdown(self, text: str) -> list[dict]:
        """Parse Markdown heading structure and chunk within each section."""
        sections = _split_by_headings(text)
        chunks: list[dict] = []

        for section in sections:
            section_text = section["text"]
            section_title = section["title"]
            section_level = section["level"]
            section_start = section["char_start"]

            if not section_text.strip():
                continue

            sub_chunks = self._semantic_chunks(section_text, base_offset=section_start)

            for sc in sub_chunks:
                refs = _extract_links(sc["text"])
                chunks.append(
                    {
                        "text": sc["text"],
                        "section_title": section_title,
                        "section_level": section_level,
                        "char_start": sc["char_start"],
                        "char_end": sc["char_end"],
                        "references": refs,
                        "short": sc.get("short", False),
                    }
                )

        return _join_short_chunks(chunks, text)

    # ------------------------------------------------------------------
    # Plain text chunking
    # ------------------------------------------------------------------

    def _chunk_plain(self, text: str) -> list[dict]:
        """Chunk plain text (no heading structure)."""
        sub_chunks = self._semantic_chunks(text, base_offset=0)
        result: list[dict] = []
        for sc in sub_chunks:
            refs = _extract_links(sc["text"])
            result.append(
                {
                    "text": sc["text"],
                    "section_title": None,
                    "section_level": None,
                    "char_start": sc["char_start"],
                    "char_end": sc["char_end"],
                    "references": refs,
                    "short": sc.get("short", False),
                }
            )
        return _join_short_chunks(result, text)

    # ------------------------------------------------------------------
    # Core semantic chunking
    # ------------------------------------------------------------------

    def _semantic_chunks(self, text: str, *, base_offset: int = 0) -> list[dict]:
        """Split *text* into semantic chunks.

        Uses embedding-based boundary detection when an embedder is available,
        otherwise falls back to structure-aware fixed-size splitting.

        :param text: Section or document text to split.
        :param base_offset: Character offset of *text* within the source file.
        :return: List of ``{"text", "char_start", "char_end"}`` dicts.
        """
        sentences = _split_sentences(text)
        if not sentences:
            return []

        if self.embedder is not None:
            return self._semantic_boundary_chunks(sentences, text, base_offset)
        return self._fixed_size_chunks(sentences, text, base_offset)

    def _semantic_boundary_chunks(
        self, sentences: list[str], full_text: str, base_offset: int
    ) -> list[dict]:
        """Embedding-based chunking: split at semantic topic boundaries.

        Embeds all sentences, computes consecutive cosine similarities,
        and starts a new chunk when similarity falls below the threshold.
        Also splits mechanically when a chunk exceeds *chunk_size*.
        """
        import numpy as np  # pylint: disable=import-outside-toplevel

        if self.embedder is None:
            return self._fixed_size_chunks(sentences, full_text, base_offset)

        # Batch-embed all sentences
        try:
            vecs = self.embedder.embed_texts(sentences)
        except Exception:  # pylint: disable=broad-exception-caught
            # Fall back to fixed-size on embedding failure
            return self._fixed_size_chunks(sentences, full_text, base_offset)

        # Compute cosine similarities between consecutive sentence vectors
        sims: list[float] = []
        for i in range(len(vecs) - 1):
            a = np.asarray(vecs[i], dtype="float32")
            b = np.asarray(vecs[i + 1], dtype="float32")
            na, nb = np.linalg.norm(a), np.linalg.norm(b)
            if na > 0 and nb > 0:
                sims.append(float(np.dot(a, b) / (na * nb)))
            else:
                sims.append(1.0)

        # Group sentences into chunks at boundary points
        groups: list[list[str]] = [[sentences[0]]]
        for i, sim in enumerate(sims):
            next_sent = sentences[i + 1]
            current_text = " ".join(groups[-1])

            # Start a new chunk if: semantic boundary OR size exceeded
            if (
                sim < self.similarity_threshold
                or len(current_text) + len(next_sent) > self.chunk_size
            ):
                groups.append([next_sent])
            else:
                groups[-1].append(next_sent)

        return _groups_to_chunks(groups, full_text, base_offset, self.min_chunk_chars)

    def _fixed_size_chunks(
        self, sentences: list[str], full_text: str, base_offset: int
    ) -> list[dict]:
        """Structure-aware fixed-size chunking (no embedder required).

        Groups sentences until *chunk_size* is reached, then starts a new chunk
        with *chunk_overlap* characters of lookahead.
        """
        groups: list[list[str]] = [[]]
        for sent in sentences:
            current = " ".join(groups[-1])
            if groups[-1] and len(current) + len(sent) > self.chunk_size:
                # Overlap: carry last sentence(s) into the new chunk
                overlap_sents: list[str] = []
                carried = 0
                for prev in reversed(groups[-1]):
                    if carried + len(prev) > self.chunk_overlap:
                        break
                    overlap_sents.insert(0, prev)
                    carried += len(prev)
                groups.append(overlap_sents + [sent])
            else:
                groups[-1].append(sent)

        return _groups_to_chunks(groups, full_text, base_offset, self.min_chunk_chars)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _split_by_headings(text: str) -> list[dict]:
    """Split Markdown text into sections delimited by ATX headings.

    Returns a list of section dicts:
    ``{"title": str|None, "level": int|None, "text": str, "char_start": int}``

    The preamble before the first heading becomes a section with ``title=None``.

    :param text: Raw Markdown document text.
    :return: List of section dicts.
    """
    sections: list[dict] = []
    last_pos = 0
    last_title: str | None = None
    last_level: int | None = None

    for m in _HEADING.finditer(text):
        # Emit the text up to this heading as the previous section's body
        prev_text = text[last_pos : m.start()]
        if prev_text.strip() or last_title is not None:
            sections.append(
                {
                    "title": last_title,
                    "level": last_level,
                    "text": prev_text,
                    "char_start": last_pos,
                }
            )
        last_title = m.group(2).strip()
        last_level = len(m.group(1))
        last_pos = m.end()

    # Remaining text after the last heading
    tail = text[last_pos:]
    if tail.strip() or last_title is not None:
        sections.append(
            {
                "title": last_title,
                "level": last_level,
                "text": tail,
                "char_start": last_pos,
            }
        )

    # If no headings at all, treat entire doc as one section
    if not sections:
        sections.append({"title": None, "level": None, "text": text, "char_start": 0})

    return sections


def _split_sentences(text: str) -> list[str]:
    """Split *text* into sentences using lightweight regex.

    Falls back to paragraph splitting when sentence splitting yields too few
    sentences (good for bullet lists and tables).

    :param text: Input text.
    :return: Non-empty sentence strings.
    """
    sents = [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]
    if len(sents) <= 1:
        # Try paragraph splitting as fallback
        sents = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not sents:
        sents = [text.strip()] if text.strip() else []
    return sents


def _groups_to_chunks(
    groups: list[list[str]],
    full_text: str,
    base_offset: int,
    min_chunk_chars: int,
) -> list[dict]:
    """Convert sentence groups into chunk dicts with character offsets.

    A chunk's text is the source slice it spans, so the blank line between
    two paragraphs (a play's speaker cue and its speech) survives. When the
    slice does not hold exactly the group's words, which happens when a
    sentence cannot be located, the sentences joined with spaces are used
    instead. Length checks use the joined form either way, so where chunks
    split does not depend on whitespace.

    :param groups: List of sentence lists.
    :param full_text: Original section text (used to locate char offsets).
    :param base_offset: Character offset of *full_text* in the source file.
    :param min_chunk_chars: A group shorter than this is not a chunk of its
        own: it joins the chunk before it. A short first group is returned
        with ``"short": True`` so the caller can join it across a heading.
    :return: List of ``{"text", "char_start", "char_end"}`` dicts.
    """
    chunks: list[dict] = []
    search_from = 0

    for group in groups:
        if not group:
            continue
        chunk_text = " ".join(group)
        short = len(chunk_text) < min_chunk_chars

        span = _locate_group(group, full_text, search_from)
        if span is not None:
            pos, end_pos = span
            chunk_text = full_text[pos:end_pos]
        else:
            # Locate the chunk in the full section text
            first_sent = group[0]
            pos = full_text.find(first_sent, search_from)
            if pos == -1:
                pos = search_from

            last_sent = group[-1]
            end_pos = full_text.find(last_sent, pos)
            if end_pos == -1:
                end_pos = pos + len(chunk_text)
            else:
                end_pos += len(last_sent)

        if short and chunks:
            prev = chunks[-1]
            end = max(prev["char_end"], base_offset + end_pos)
            prev["text"] = full_text[prev["char_start"] - base_offset : end - base_offset]
            prev["char_end"] = end
        else:
            chunk = {
                "text": chunk_text,
                "char_start": base_offset + pos,
                "char_end": base_offset + end_pos,
            }
            if short:
                chunk["short"] = True
            chunks.append(chunk)
        search_from = pos

    return chunks


def _join_short_chunks(chunks: list[dict], text: str) -> list[dict]:
    """Join each chunk flagged ``short`` to the chunk before it, across headings.

    A section whose whole text is under the minimum (a one-line speech under a
    speaker heading) has no chunk of its own to join, so it joins the previous
    section's last chunk, heading and all; the first one in a document joins
    the next chunk instead. A document with no other chunk keeps it, so no
    text is dropped.

    :param chunks: Chunk dicts in document order, with absolute offsets.
    :param text: The whole document the offsets point into.
    :return: Chunk dicts with no ``short`` flag left.
    """
    out: list[dict] = []
    pending: dict | None = None
    for chunk in chunks:
        if chunk.pop("short", False):
            if out:
                prev = out[-1]
                prev["char_end"] = max(prev["char_end"], chunk["char_end"])
                prev["text"] = text[prev["char_start"] : prev["char_end"]]
                prev["references"] = _extract_links(prev["text"])
            elif pending is None:
                pending = chunk
            else:
                pending["char_end"] = chunk["char_end"]
                pending["text"] = text[pending["char_start"] : pending["char_end"]]
            continue
        if pending is not None:
            chunk["char_start"] = pending["char_start"]
            chunk["text"] = text[chunk["char_start"] : chunk["char_end"]]
            chunk["references"] = _extract_links(chunk["text"])
            pending = None
        out.append(chunk)
    if pending is not None:
        pending["references"] = _extract_links(pending["text"])
        out.append(pending)
    return out


def _locate_group(group: list[str], full_text: str, search_from: int) -> tuple[int, int] | None:
    """Find the span of *full_text* that holds *group*'s sentences, in order.

    A play repeats short sentences ("MACBETH.", "Knock, knock!") within a
    chunk's reach, so the first copy of the first or last sentence is not
    always the chunk's. Each copy of the first sentence is tried in turn, and
    a span counts only when it holds exactly the group's words.

    :param group: The chunk's sentences.
    :param full_text: Section text the sentences came from.
    :param search_from: Offset to start looking from.
    :return: ``(start, end)`` offsets in *full_text*, or ``None`` if no span matches.
    """
    words = " ".join(group).split()
    start = full_text.find(group[0], search_from)
    while start != -1:
        cursor = start
        for sent in group:
            found = full_text.find(sent, cursor)
            if found == -1:
                return None
            cursor = found + len(sent)
        if full_text[start:cursor].split() == words:
            return start, cursor
        start = full_text.find(group[0], start + 1)
    return None


def _extract_links(text: str) -> list[str]:
    """Extract all hyperlink hrefs from Markdown text.

    :param text: Chunk text (Markdown).
    :return: List of raw href strings.
    """
    hrefs: list[str] = []
    for m in _LINK.finditer(text):
        hrefs.append(m.group(2).strip())
    for m in _REF_LINK.finditer(text):
        hrefs.append(m.group(1).strip())
    return hrefs


# ---------------------------------------------------------------------------
# Sentence-group chunker (diary-transformer Phase 2 strategy)
# ---------------------------------------------------------------------------


class SentenceGroupChunker:
    """Chunk text by grouping a fixed number of consecutive sentences.

    This is the sentence-group strategy from diary_kg's multipass pipeline:
    group exactly *sentences_per_chunk* sentences into each chunk, respecting
    Markdown section boundaries as hard split points.

    No embedder is required — this strategy is fast and produces predictable
    chunk sizes (~400-500 chars with default settings).

    :param sentences_per_chunk: Number of sentences per chunk (default: 4).
    :param min_chunk_chars: Minimum characters before a chunk is emitted.
    """

    def __init__(
        self,
        *,
        sentences_per_chunk: int = 4,
        min_chunk_chars: int = 50,
    ) -> None:
        self.sentences_per_chunk = sentences_per_chunk
        self.min_chunk_chars = min_chunk_chars

    def chunk(self, text: str, *, file_path: str = "") -> list[dict]:
        """Chunk *text* into sentence-group segments.

        :param text: Raw document text.
        :param file_path: Corpus-relative path (used for plain-text detection).
        :return: List of chunk dicts (same schema as ``TextChunker.chunk()``).
        """
        ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else ""
        if ext in ("md", "markdown", "pdf"):
            return self._chunk_markdown(text)
        return self._chunk_plain(text)

    def _chunk_markdown(self, text: str) -> list[dict]:
        """Parse Markdown heading structure and sentence-group within each section."""
        sections = _split_by_headings(text)
        chunks: list[dict] = []

        for section in sections:
            section_text = section["text"]
            section_title = section["title"]
            section_level = section["level"]
            section_start = section["char_start"]

            if not section_text.strip():
                continue

            sub_chunks = self._sentence_group_chunks(section_text, base_offset=section_start)
            for sc in sub_chunks:
                refs = _extract_links(sc["text"])
                chunks.append(
                    {
                        "text": sc["text"],
                        "section_title": section_title,
                        "section_level": section_level,
                        "char_start": sc["char_start"],
                        "char_end": sc["char_end"],
                        "references": refs,
                        "short": sc.get("short", False),
                    }
                )

        return _join_short_chunks(chunks, text)

    def _chunk_plain(self, text: str) -> list[dict]:
        """Chunk plain text (no heading structure)."""
        sub_chunks = self._sentence_group_chunks(text, base_offset=0)
        result: list[dict] = []
        for sc in sub_chunks:
            refs = _extract_links(sc["text"])
            result.append(
                {
                    "text": sc["text"],
                    "section_title": None,
                    "section_level": None,
                    "char_start": sc["char_start"],
                    "char_end": sc["char_end"],
                    "references": refs,
                    "short": sc.get("short", False),
                }
            )
        return _join_short_chunks(result, text)

    def _sentence_group_chunks(self, text: str, *, base_offset: int = 0) -> list[dict]:
        """Group consecutive sentences into fixed-count chunks.

        :param text: Section or document text.
        :param base_offset: Character offset of *text* in the source file.
        :return: List of ``{"text", "char_start", "char_end"}`` dicts.
        """
        sentences = _split_sentences(text)
        if not sentences:
            return []

        groups: list[list[str]] = []
        for i in range(0, len(sentences), self.sentences_per_chunk):
            group = sentences[i : i + self.sentences_per_chunk]
            groups.append(group)

        return _groups_to_chunks(groups, text, base_offset, self.min_chunk_chars)


# ---------------------------------------------------------------------------
# Verse chunker (sacred texts, poetry with chapter:verse anchors)
# ---------------------------------------------------------------------------


class VerseChunker:
    """Chunker for verse-structured documents (sacred texts, annotated poetry).

    Recognises lines of the form ``chapter:verse text…`` (e.g. KJV Bible) and
    splits the document into chunks of *verses_per_chunk* consecutive verses,
    preserving canonical address metadata (book, chapter, verse_start/end).

    The algorithm:

    1. Skip the preamble (anything before the first verse reference).
    2. Use ``_split_by_headings`` to identify book sections (``##`` headings).
    3. Within each book section, collect verses by scanning ``_VERSE_REF``
       anchors and joining soft-wrapped continuation lines.
    4. Chunk a section's text before its first verse (a prologue, or a whole
       section with no verse numbers) as prose, with no verse address.
    5. Group verses into chunks of *verses_per_chunk*.
    6. Emit chunk dicts with the standard schema **plus** the extra fields
       ``content_type``, ``book``, ``chapter``, ``verse_start``, ``verse_end``.

    :param verses_per_chunk: Number of verses to group into each chunk (default: 5).
    :param min_chunk_chars: Drop chunks shorter than this threshold.
    """

    VERSE_DETECTION_THRESHOLD = 0.10  # fraction of non-blank lines that must be verse refs
    MIN_PROSE_CHARS = 50  # shorter unnumbered text is a subtitle, not a chunk

    def __init__(
        self,
        *,
        verses_per_chunk: int = 5,
        min_chunk_chars: int = 30,
    ) -> None:
        self.verses_per_chunk = verses_per_chunk
        self.min_chunk_chars = min_chunk_chars

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @staticmethod
    def is_verse_document(text: str) -> bool:
        """Return ``True`` if *text* looks like a verse-structured document.

        Heuristic: more than 10 % of non-blank lines start with a
        ``chapter:verse`` reference pattern.

        :param text: Raw document text.
        :return: ``True`` if verse-structured.
        """
        lines = text.splitlines()
        non_blank = [ln for ln in lines if ln.strip()]
        if not non_blank:
            return False
        verse_lines = sum(1 for ln in non_blank if _VERSE_REF.match(ln))
        return verse_lines / len(non_blank) > VerseChunker.VERSE_DETECTION_THRESHOLD

    def chunk(self, text: str, *, file_path: str = "") -> list[dict]:
        """Chunk *text* into verse-group segments.

        :param text: Raw document text.
        :param file_path: Corpus-relative path (unused here but kept for API parity).
        :return: List of chunk dicts with verse metadata.
        """
        # Find the offset of the first real verse so we can skip TOC preamble
        first_verse = _VERSE_REF.search(text)
        if first_verse is None:
            # No verse refs found — fall back to plain-text chunking
            return _plain_verse_fallback(text, self.min_chunk_chars)

        content_start = self._find_content_start(text, first_verse.start())
        content_text = text[content_start:]

        sections = _split_by_headings(content_text)
        chunks: list[dict] = []

        for section in sections:
            book = section["title"]
            section_level = section["level"]
            section_text = section["text"]
            # char offsets are relative to content_text; shift to full-file offsets
            section_base = content_start + section["char_start"]

            if not section_text.strip():
                continue

            chunks.extend(self._chunk_unnumbered(section, base_offset=section_base))
            book_chunks = self._chunk_book_section(
                section_text,
                book=book,
                section_level=section_level,
                base_offset=section_base,
            )
            chunks.extend(book_chunks)

        return chunks

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _find_content_start(self, text: str, first_verse_pos: int) -> int:
        """Return the start of the nearest preceding ``##`` heading or the first
        verse position itself, whichever is earlier.

        This lets us include the book heading that immediately precedes the
        first verse block, rather than discarding it as TOC.

        :param text: Full document text.
        :param first_verse_pos: Character position of the first verse ref.
        :return: Character position where content ingestion should start.
        """
        # Walk backwards through headings to find the last one before the first verse
        last_heading_before = None
        for m in _HEADING.finditer(text[:first_verse_pos]):
            last_heading_before = m

        if last_heading_before is not None:
            return last_heading_before.start()
        return first_verse_pos

    def _chunk_unnumbered(self, section: dict, *, base_offset: int) -> list[dict]:
        """Chunk a section's text before its first verse as prose.

        :param section: Section dict from ``_split_by_headings``.
        :param base_offset: Character offset of the section text in the source file.
        :return: List of prose chunk dicts, empty for a subtitle or no text.
        """
        first_verse = _VERSE_REF.search(section["text"])
        prose = section["text"][: first_verse.start()] if first_verse else section["text"]
        if len(prose.strip()) < self.MIN_PROSE_CHARS:
            return []

        chunks = SentenceGroupChunker(sentences_per_chunk=self.verses_per_chunk).chunk(prose)
        for c in chunks:
            c["section_title"] = section["title"]
            c["section_level"] = section["level"]
            c["char_start"] += base_offset
            c["char_end"] += base_offset
        return chunks

    def _chunk_book_section(
        self,
        section_text: str,
        *,
        book: str | None,
        section_level: int | None,
        base_offset: int,
    ) -> list[dict]:
        """Parse all verses in one book section and group them into chunks.

        :param section_text: Text of the book section (after its ## heading).
        :param book: Book name from the heading.
        :param section_level: Heading level of the book heading.
        :param base_offset: Character offset of *section_text* in the source file.
        :return: List of chunk dicts.
        """
        verses = self._parse_verses(section_text, base_offset=base_offset)
        if not verses:
            return []

        # Group by chapter, then into verse windows
        chapters: dict[int, list[dict]] = {}
        for v in verses:
            chapters.setdefault(v["chapter"], []).append(v)

        chunks: list[dict] = []
        for chapter_num in sorted(chapters):
            chapter_verses = chapters[chapter_num]
            for i in range(0, len(chapter_verses), self.verses_per_chunk):
                group = chapter_verses[i : i + self.verses_per_chunk]
                chunk_text = " ".join(v["text"] for v in group)
                if len(chunk_text) < self.min_chunk_chars and i > 0:
                    prev = chunks[-1]
                    prev["text"] += " " + chunk_text
                    prev["char_end"] = group[-1]["char_end"]
                    prev["verse_end"] = group[-1]["verse"]
                    continue
                chunks.append(
                    {
                        "text": chunk_text,
                        "section_title": book,
                        "section_level": section_level,
                        "char_start": group[0]["char_start"],
                        "char_end": group[-1]["char_end"],
                        "references": [],
                        "content_type": "verse",
                        "book": book,
                        "chapter": chapter_num,
                        "verse_start": group[0]["verse"],
                        "verse_end": group[-1]["verse"],
                    }
                )

        return chunks

    def _parse_verses(self, text: str, *, base_offset: int = 0) -> list[dict]:
        """Extract individual verse dicts from a book section's text.

        Each verse dict: ``{"chapter": int, "verse": int, "text": str,
        "char_start": int, "char_end": int}``.

        Soft-wrapped continuation lines (lines that do NOT start with a verse
        ref) are joined to the preceding verse.

        :param text: Book section text (no heading line).
        :param base_offset: Byte offset of *text* in the full source file.
        :return: List of verse dicts in document order.
        """
        matches = list(_VERSE_REF.finditer(text))
        if not matches:
            return []

        verses: list[dict] = []
        for idx, m in enumerate(matches):
            chapter = int(m.group(1))
            verse_num = int(m.group(2))
            v_start = m.start()
            v_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)

            # Raw text from end of the ref prefix to the next verse (or EOF)
            raw = text[m.end() : v_end]
            # Normalise: collapse line breaks and extra whitespace
            verse_text = " ".join(raw.split())

            if not verse_text:
                continue

            verses.append(
                {
                    "chapter": chapter,
                    "verse": verse_num,
                    "text": verse_text,
                    "char_start": base_offset + v_start,
                    "char_end": base_offset + v_end,
                }
            )

        return verses


def _plain_verse_fallback(text: str, min_chunk_chars: int) -> list[dict]:
    """Return a single chunk for documents with no verse refs.

    :param text: Full document text.
    :param min_chunk_chars: Unused; kept for the call signature. A short
        document is still one chunk, so no text is dropped.
    :return: List of chunk dicts (0 or 1 elements).
    """
    stripped = text.strip()
    if not stripped:
        return []
    return [
        {
            "text": stripped,
            "section_title": None,
            "section_level": None,
            "char_start": 0,
            "char_end": len(text),
            "references": [],
            "content_type": "verse",
            "book": None,
            "chapter": None,
            "verse_start": None,
            "verse_end": None,
        }
    ]


# ---------------------------------------------------------------------------
# Hadith chunker (collections of numbered reports, each opened by a citation)
# ---------------------------------------------------------------------------


class HadithChunker:
    """Chunker for hadith collections: one report per chunk, never split.

    Recognises paragraphs that open with a bold citation, ``**Bukhari 12**``,
    and makes each report one chunk: the citation, the text, and any paragraphs
    that follow it (a compiler's note, for instance) up to the next citation or
    heading. A report is the unit a reader cites and a search must return, so
    it is kept whole whatever its length; the index embeds a long chunk in
    windows, so none of it is lost to the embedder's input limit.

    Text between a heading and its first report (a chapter preface) becomes a
    chunk of its own, with no hadith address.

    Each hadith chunk carries the standard schema plus ``content_type``
    ``"hadith"``, ``book`` (the collection named in the citation) and
    ``verse_start`` / ``verse_end`` (the report's number), the same address
    fields the verse chunker fills. A citation that covers several numbers,
    ``**Bukhari 272, 273**`` or ``**Bukhari 5709-5712**``, sets ``verse_start``
    to the first and ``verse_end`` to the last; a lettered number, ``402b``, is
    its own report at address 402.

    :param min_chunk_chars: Drop preface chunks shorter than this. A report is
                            never dropped.
    """

    HADITH_DETECTION_THRESHOLD = 0.10  # fraction of non-blank lines that must open a report
    MIN_REPORTS = 3

    def __init__(self, *, min_chunk_chars: int = 50) -> None:
        self.min_chunk_chars = min_chunk_chars

    @staticmethod
    def is_hadith_document(text: str) -> bool:
        """Return ``True`` if *text* looks like a hadith collection.

        Heuristic: at least three lines, and more than 10 % of the non-blank
        lines that are not headings, open with a ``**Collection N**`` citation.

        :param text: Raw document text.
        :return: ``True`` if the document is a collection of cited reports.
        """
        body = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
        if not body:
            return False
        reports = sum(1 for ln in body if _HADITH_REF.match(ln))
        return (
            reports >= HadithChunker.MIN_REPORTS
            and reports / len(body) > HadithChunker.HADITH_DETECTION_THRESHOLD
        )

    def chunk(self, text: str, *, file_path: str = "") -> list[dict]:
        """Chunk *text* into one chunk per report.

        :param text: Raw document text.
        :param file_path: Corpus-relative path (unused here but kept for API parity).
        :return: List of chunk dicts, in document order.
        """
        chunks: list[dict] = []
        for section in _split_by_headings(text):
            body = section["text"]
            base = section["char_start"]
            matches = list(_HADITH_REF.finditer(body))
            preface_end = matches[0].start() if matches else len(body)

            preface = self._span(body, 0, preface_end, base, section)
            if preface is not None and len(preface["text"]) >= self.min_chunk_chars:
                chunks.append(preface)

            for idx, m in enumerate(matches):
                end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
                report = self._span(body, m.start(), end, base, section)
                if report is None:
                    continue
                first = int(m.group(2))
                rest = re.findall(r"\d+", m.group(3))
                report.update(
                    content_type="hadith",
                    book=m.group(1).strip(),
                    chapter=None,
                    verse_start=first,
                    verse_end=int(rest[-1]) if rest else first,
                )
                chunks.append(report)
        return chunks

    @staticmethod
    def _span(body: str, start: int, end: int, base: int, section: dict) -> dict | None:
        """Build a chunk dict for ``body[start:end]``, trimmed of outer whitespace.

        :param body: Text of the section, without its heading line.
        :param start: Start offset within *body*.
        :param end: End offset within *body*.
        :param base: Offset of *body* in the source file.
        :param section: The section dict from ``_split_by_headings``.
        :return: The chunk dict, or ``None`` if the span is blank.
        """
        raw = body[start:end]
        stripped = raw.strip()
        if not stripped:
            return None
        lead = len(raw) - len(raw.lstrip())
        char_start = base + start + lead
        return {
            "text": stripped,
            "section_title": section["title"],
            "section_level": section["level"],
            "char_start": char_start,
            "char_end": char_start + len(stripped),
            "references": _extract_links(stripped),
        }


# ---------------------------------------------------------------------------
# Chunker factory
# ---------------------------------------------------------------------------


def chunker_for(
    strategy: Literal["semantic", "sentence_group", "fixed", "verse", "hadith"] = "semantic",
    **kwargs,
) -> TextChunker | SentenceGroupChunker | VerseChunker | HadithChunker:
    """Factory: create the appropriate chunker for *strategy*.

    :param strategy: ``"semantic"`` (embedding-based), ``"sentence_group"``
                     (fixed N sentences), ``"fixed"`` (size-based),
                     ``"verse"`` (verse-anchor structured documents), or
                     ``"hadith"`` (one cited report per chunk).
    :param kwargs: Forwarded to the chosen chunker's ``__init__``.
    :return: A chunker instance.
    """
    if strategy == "sentence_group":
        return SentenceGroupChunker(
            sentences_per_chunk=kwargs.get("sentences_per_chunk", 4),
            min_chunk_chars=kwargs.get("min_chunk_chars", 50),
        )
    if strategy == "verse":
        return VerseChunker(
            verses_per_chunk=kwargs.get("sentences_per_chunk", 5),
            min_chunk_chars=kwargs.get("min_chunk_chars", 30),
        )
    if strategy == "hadith":
        return HadithChunker(min_chunk_chars=kwargs.get("min_chunk_chars", 50))
    # "semantic" and "fixed" both use TextChunker; "fixed" just omits the embedder
    return TextChunker(
        chunk_size=kwargs.get("chunk_size", 512),
        chunk_overlap=kwargs.get("chunk_overlap", 64),
        similarity_threshold=kwargs.get("similarity_threshold", 0.75),
        embedder=kwargs.get("embedder"),
        min_chunk_chars=kwargs.get("min_chunk_chars", 50),
    )
