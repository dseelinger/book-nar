import unittest

from booknar import sentences


class Sentences(unittest.TestCase):
    def test_titles_and_initials_stay_inside_their_sentence(self):
        self.assertEqual(sentences.split("Mr. Hale met H. G. Wells at the inn. They talked until dawn."),
                         ["Mr. Hale met H. G. Wells at the inn.", "They talked until dawn."])

    def test_questions_exclamations_and_closing_quotes_end_a_sentence(self):
        self.assertEqual(sentences.split("“Who goes there?” No answer came! So I waited."),
                         ["“Who goes there?”", "No answer came!", "So I waited."])

    def test_a_full_stop_before_a_lowercase_word_ends_no_sentence(self):
        text = "It was 3 p.m. and raining, i.e. a bad day."
        self.assertEqual(sentences.split(text), [text])

    def test_the_pronoun_i_ends_a_sentence(self):
        self.assertEqual(sentences.split("So did I. Then we left."), ["So did I.", "Then we left."])
