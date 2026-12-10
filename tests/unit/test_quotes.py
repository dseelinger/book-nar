import unittest

from booknar import quotes


def paragraph(pid, *texts):
    return {"id": pid, "sentences": [{"id": f"{pid}.s{i:03d}", "text": t} for i, t in enumerate(texts, 1)]}


# Real paragraphs of The Count of Monte Cristo; the long ones are cut short.
P067 = paragraph("c033.p067", "“I forewarn you, Signor Pastrini, that I shall not believe one word of what you are "
                 "going to tell us; having told you this, begin.")
P068 = paragraph("c033.p068", "“Once upon a time\ufeff—”")
P201 = paragraph("c033.p201", "“ ‘Yes,’ replied Teresa with astonishment; ‘but I was mad to utter such a wish.’")
P202 = paragraph("c033.p202", "“ ‘And I replied, “Very well, you shall have it.” ’")
P203 = paragraph("c033.p203", "“ ‘Yes,’ replied the young girl, whose astonishment increased at every word uttered "
                 "by Luigi, ‘but of course your reply was only to please me.’")
P220 = paragraph("c033.p220", "“ ‘Luigi Vampa,’ replied the shepherd, with the same air as he would have replied, "
                 "Alexander, King of Macedon.", "‘And yours?’")
P221 = paragraph("c033.p221", "“ ‘I,’ said the traveller, ‘am called Sinbad the Sailor.’ ”")
P222 = paragraph("c033.p222", "Franz d’Épinay started with surprise.")
OPENING = paragraph("c033.p222", "“Go on.”")  # made up: a paragraph that would continue an open quotation
P054 = paragraph("c075.p054", "“ ‘The undersigned Louis-Jacques Beaurepaire, lieutenant-colonel of artillery,")
P055 = paragraph("c075.p055", "“ ‘A note was in consequence addressed to General de Quesnel.",
                 "“What must be done then?” asked the general.\ufeff—“I have my carriage here,” said the president.")
P056 = paragraph("c075.p056", "“ ‘ “Have you, then, so much confidence in your servant that you can entrust him "
                 "with a secret you will not allow me to know?”")


def length(p):
    return sum(len(s["text"]) for s in p["sentences"])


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

    def test_a_quotation_continues_through_a_nested_quotation(self):
        chapter = [P201, P202, P203]
        self.assertEqual(quotes.carried(chapter), {
            "c033.p202": quotes.Carried("c033.p201.q1", length(P202)),
            "c033.p203": quotes.Carried("c033.p201.q1", length(P203))})
        self.assertEqual(quotes.continuations(chapter), {
            "c033.p202.q1": "c033.p201.q1", "c033.p202.q2": "c033.p201.q1", "c033.p203.q1": "c033.p201.q1"})

    def test_a_paragraph_after_a_closed_quotation_does_not_continue(self):
        carried = {"c033.p221": quotes.Carried("c033.p220.q1", length(P221))}
        self.assertEqual(quotes.carried([P220, P221, P222]), carried)
        self.assertEqual(quotes.carried([P220, P221, OPENING]), carried)

    def test_narration_after_an_inner_closing_mark_is_in_the_carried_region(self):
        chapter = [P054, P055, P056]
        regions = quotes.carried(chapter)
        self.assertEqual(regions["c075.p055"], quotes.Carried("c075.p054.q1", length(P055)))
        president = "".join(s["text"] for s in P055["sentences"]).index("said the president")
        self.assertLess(president, regions["c075.p055"].end)
        self.assertEqual(regions["c075.p056"].head, "c075.p054.q1")
        self.assertEqual(set(quotes.continuations(chapter).values()), {"c075.p054.q1"})

    def test_a_missing_closing_mark_makes_the_next_quotation_a_continuation(self):
        self.assertEqual(quotes.continuations([P067, P068]), {"c033.p068.q1": "c033.p067.q1"})

    def test_a_chapters_first_paragraph_does_not_continue(self):
        self.assertEqual(quotes.carried([P203]), {})

    def test_a_quotation_opened_after_the_carried_region_is_its_own_head(self):
        chapter = [paragraph("c001.p001", "“One"), paragraph("c001.p002", "“two,” he said. “Three"),
                   paragraph("c001.p003", "“four.”")]
        self.assertEqual(quotes.continuations(chapter),
                         {"c001.p002.q1": "c001.p001.q1", "c001.p003.q1": "c001.p002.q2"})


if __name__ == "__main__":
    unittest.main()
