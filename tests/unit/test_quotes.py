import unittest

from booknar import quotes


def paragraph(pid, *texts):
    return {"id": pid, "sentences": [{"id": f"{pid}.s{i:03d}", "text": t} for i, t in enumerate(texts, 1)]}


def kinds(parsed, sentence=0):
    return [(s.kind, s.quotation) for s in parsed.sentences[sentence]]


class QuotesTest(unittest.TestCase):
    def test_speech_narration_speech_makes_two_quotations(self):
        text = "“I hope,” said Mr. Lorry, after another pause of feeble sympathy and humility, “that you accompany Miss Manette to France?”"
        parsed = quotes.parse(paragraph("c004.p099", text))
        self.assertEqual([s.text for s in parsed.sentences[0]], [
            "“I hope,”", " said Mr. Lorry, after another pause of feeble sympathy and humility, ",
            "“that you accompany Miss Manette to France?”"])
        self.assertEqual(kinds(parsed), [("speech", "c004.p099.q1"), ("narration", None), ("speech", "c004.p099.q2")])
        self.assertEqual([q.id for q in parsed.quotations], ["c004.p099.q1", "c004.p099.q2"])

    def test_an_apostrophe_is_not_a_quote_mark(self):
        parsed = quotes.parse(paragraph("c004.p028", "He set down his glass untouched.", "“This is Mam’selle!” said he."))
        self.assertEqual(kinds(parsed, 0), [("narration", None)])
        self.assertEqual([s.text for s in parsed.sentences[1]], ["“This is Mam’selle!”", " said he."])
        self.assertEqual([q.sentences for q in parsed.quotations], [["c004.p028.s002"]])

    def test_a_wordless_span_joins_the_span_after_it(self):
        text = "(“I really think this must be a man!” was Mr. Lorry’s breathless reflection, simultaneously with his coming against the wall.)"
        parsed = quotes.parse(paragraph("c004.p092", text))
        self.assertEqual([s.text for s in parsed.sentences[0]], [
            "(“I really think this must be a man!”",
            " was Mr. Lorry’s breathless reflection, simultaneously with his coming against the wall.)"])
        self.assertEqual(kinds(parsed)[0], ("speech", "c004.p092.q1"))

    def test_a_wordless_last_span_joins_the_one_before_it(self):
        parsed = quotes.parse(paragraph("c001.p001", "He said “go”", "“—”"))
        self.assertEqual([s.text for s in parsed.sentences[0]], ["He said ", "“go”"])
        self.assertEqual([s.text for s in parsed.sentences[1]], ["“—”"])
        self.assertEqual(kinds(parsed, 1), [("narration", None)])

    def test_a_sentence_without_words_stays_one_narration_span(self):
        parsed = quotes.parse(paragraph("c001.p002", "—— —— ——"))
        self.assertEqual(kinds(parsed), [("narration", None)])
        self.assertEqual(parsed.quotations, [])

    def test_a_closing_mark_alone_makes_the_start_of_the_paragraph_speech(self):
        text = "Good day!” said Monsieur Defarge, looking down at the white head that bent low over the shoemaking."
        parsed = quotes.parse(paragraph("c006.p002", text))
        self.assertEqual([s.text for s in parsed.sentences[0]], [
            "Good day!”", " said Monsieur Defarge, looking down at the white head that bent low over the shoemaking."])
        self.assertEqual(kinds(parsed), [("speech", "c006.p002.q1"), ("narration", None)])

    def test_a_quotation_not_closed_runs_to_the_end_of_the_paragraph(self):
        parsed = quotes.parse(paragraph(
            "c016.p012",
            "“Having thus arranged my dwelling and carpeted it with clean straw, I retired, for I saw the figure of a man at a distance, and I remembered too well my treatment the night before to trust myself in his power.",
            "I had first, however, provided for my sustenance for that day by a loaf of coarse bread.",
            "The floor was a little raised, so that it was kept perfectly dry."))
        for i in range(3):
            self.assertEqual(kinds(parsed, i), [("speech", "c016.p012.q1")])
        self.assertEqual([q.sentences for q in parsed.quotations],
                         [["c016.p012.s001", "c016.p012.s002", "c016.p012.s003"]])

    def test_single_quotes_stay_inside_the_quotation_around_them(self):
        parsed = quotes.parse(paragraph(
            "c018.p007",
            "“As night came on, Agatha and the Arabian retired early.",
            "When they separated Felix kissed the hand of the stranger and said, ‘Good night sweet Safie.’",
            "He sat up much longer, conversing with his father."))
        for i in range(3):
            self.assertEqual(kinds(parsed, i), [("speech", "c018.p007.q1")])

    def test_a_second_opening_mark_closes_the_first_quotation(self):
        parsed = quotes.parse(paragraph("c001.p003", "“One two “three four” five"))
        self.assertEqual([s.text for s in parsed.sentences[0]], ["“One two ", "“three four”", " five"])
        self.assertEqual(kinds(parsed), [("speech", "c001.p003.q1"), ("speech", "c001.p003.q2"), ("narration", None)])

    def test_every_sentence_joins_back_to_its_text(self):
        texts = ["Plain.", "“A,” he said, “B.", "C.” D", "(“”)"]
        parsed = quotes.parse(paragraph("c001.p004", *texts))
        self.assertEqual(["".join(s.text for s in spans) for spans in parsed.sentences], texts)


if __name__ == "__main__":
    unittest.main()
