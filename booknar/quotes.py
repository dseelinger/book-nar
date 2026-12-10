"""Finds the quotations in a paragraph and cuts each sentence into narration and speech spans.

Only the curly double quote marks are read. `parse` starts every paragraph outside a quotation;
`carried` and `continuations` find the quotations that run on over paragraphs.
"""

from collections import namedtuple

OPEN = "“"
CLOSE = "”"

Span = namedtuple("Span", "kind text quotation")  # kind: "narration" or "speech"; quotation: its ID or None
Quotation = namedtuple("Quotation", "id sentences")  # sentences: the IDs of the sentences it touches
Parsed = namedtuple("Parsed", "sentences quotations")  # sentences: a list of spans for each sentence
Carried = namedtuple("Carried", "head end")  # head: the quotation ID continued; end: offset where the region ends


def parse(paragraph):
    """Parses a `book.json` paragraph (a dict with `id` and `sentences`).

    Each sentence's spans join back into its text. A `”` outside a quotation makes the text from the
    end of the previous quotation (the paragraph start when there is none) up to it speech.
    A span with no letter or digit joins the next span, or the previous one when it is last.
    """
    texts = [sentence["text"] for sentence in paragraph["sentences"]]
    labels = _label("".join(texts))
    sentence_spans = []
    position = 0
    for text in texts:
        sentence_spans.append(_spans(text, labels[position:position + len(text)]))
        position += len(text)
    return _number(paragraph, sentence_spans)


def carried(paragraphs):
    """`{paragraph id: Carried}` for each continuing paragraph of one chapter's `paragraphs`.

    A paragraph's depth rises by one at a `“` and falls by one, never below zero, at a `”`. A
    paragraph continues when it starts with `“` and the one before it ends above zero. Its region runs
    to where its depth first returns to zero, or to its end. Offsets are into its joined sentence
    texts.
    """
    result = {}
    head = None  # the quotation the paragraph before leaves open
    for paragraph in paragraphs:
        text = "".join(sentence["text"] for sentence in paragraph["sentences"])
        continuing = head is not None and text.lstrip().startswith(OPEN)
        depth, opened, balanced = 0, None, None
        for i, char in enumerate(text):
            if char == OPEN:
                if depth == 0:
                    opened = i
                depth += 1
            elif char == CLOSE and depth:
                depth -= 1
                if depth == 0 and balanced is None:
                    balanced = i + 1
        end = len(text) if balanced is None else balanced
        if continuing:
            result[paragraph["id"]] = Carried(head, end)
        if depth == 0:
            head = None
        elif not (continuing and opened < end):
            head = _quotation_at(parse(paragraph), opened)
    return result


def continuations(paragraphs):
    """`{quotation id: head quotation id}`, in book order, for each quotation of one chapter's
    `paragraphs` that starts inside a carried region."""
    regions = carried(paragraphs)
    result = {}
    for paragraph in paragraphs:
        region = regions.get(paragraph["id"])
        if region is None:
            continue
        for spans in place(parse(paragraph)):
            for start, span in spans:
                if span.quotation is not None and start < region.end:
                    result[span.quotation] = region.head
    return result


def place(parsed):
    """`parsed.sentences` with each span as `(offset, span)`, the offset being that of its first
    letter or digit in the paragraph's joined sentence texts."""
    position = 0
    result = []
    for spans in parsed.sentences:
        placed = []
        for span in spans:
            word = next((i for i, char in enumerate(span.text) if char.isalnum()), 0)
            placed.append((position + word, span))
            position += len(span.text)
        result.append(placed)
    return result


def _quotation_at(parsed, offset):
    """The ID of the quotation whose span holds the character at `offset`, or None."""
    position = 0
    for spans in parsed.sentences:
        for span in spans:
            position += len(span.text)
            if offset < position:
                return span.quotation
    return None


def _label(text):
    """The quotation number (from 1, or 0 for narration) of each character of `text`."""
    labels = [0] * len(text)
    count = 0
    open_from = None
    last_end = 0
    for i, char in enumerate(text):
        if char == OPEN:
            if open_from is not None:
                _fill(labels, open_from, i, count)
                last_end = i
            count += 1
            open_from = i
        elif char == CLOSE:
            if open_from is None:
                open_from = last_end
                count += 1
            _fill(labels, open_from, i + 1, count)
            last_end = i + 1
            open_from = None
    if open_from is not None:
        _fill(labels, open_from, len(text), count)
    return labels


def _fill(labels, start, end, number):
    for i in range(start, end):
        labels[i] = number


def _has_word(text):
    return any(char.isalnum() for char in text)


def _spans(text, labels):
    """`text` cut into runs of one label, as `[label, text]` pairs, with wordless runs merged."""
    runs = []
    for char, label in zip(text, labels):
        if runs and runs[-1][0] == label:
            runs[-1][1] += char
        else:
            runs.append([label, char])
    if not any(_has_word(run[1]) for run in runs):
        return [[0, text]]
    merged = []
    carry = ""
    for label, run in runs:
        if not _has_word(run):
            carry += run
            continue
        merged.append([label, carry + run])
        carry = ""
    if carry:
        merged[-1][1] += carry
    joined = [merged[0]]
    for label, run in merged[1:]:
        if joined[-1][0] == label:
            joined[-1][1] += run
        else:
            joined.append([label, run])
    return joined


def _number(paragraph, sentence_spans):
    """Numbers the quotations that kept a span, in order, and builds the result."""
    numbers = {}
    quotations = []
    by_id = {}
    result = []
    for sentence, spans in zip(paragraph["sentences"], sentence_spans):
        out = []
        for label, text in spans:
            if label == 0:
                out.append(Span("narration", text, None))
                continue
            if label not in numbers:
                numbers[label] = f"{paragraph['id']}.q{len(numbers) + 1}"
                by_id[numbers[label]] = Quotation(numbers[label], [])
                quotations.append(by_id[numbers[label]])
            quotation = by_id[numbers[label]]
            if sentence["id"] not in quotation.sentences:
                quotation.sentences.append(sentence["id"])
            out.append(Span("speech", text, numbers[label]))
        result.append(out)
    return Parsed(result, quotations)
