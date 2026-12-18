"""Narrates the split sentences of `test_narrate_voices_qwen` with the speech voice given no words, so
each batch alternates a voice with words and one without, and checks each clip's voice with the
speaker encoder."""

import unittest

from tests.integration import test_narrate_voices_qwen as voices


class QwenMixedVoices(voices.QwenVoices):
    speech_words = False


if __name__ == "__main__":
    unittest.main()
