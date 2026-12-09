"""Finds the quotations in a paragraph and cuts each sentence into narration and speech spans.

Only the curly double quote marks are read. The state at the start of a paragraph is "outside".
"""

from collections import namedtuple

OPEN = "“"
CLOSE = "”"

Span = namedtuple("Span", "kind text quotation")  # kind: "narration" or "speech"; quotation: its ID or None
Quotation = namedtuple("Quotation", "id sentences")  # sentences: the IDs of the sentences it touches
Parsed = namedtuple("Parsed", "sentences quotations")  # sentences: a list of spans for each sentence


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
