"""Speech engines. `generate(texts, seed, voices)` returns a `Generated`: one mono float clip per text,
each spoken in the `Voice` at its position in `voices` and no longer than `max_frames` allows the texts
of its model call. `memory()` returns the GPU memory figures for the last `generate` call, in MB, as a
dict.

`QwenEngine` imports torch and qwen_tts only in `load` and `prompt`. `FakeEngine` is stdlib, for tests.
`QwenDesigner` and `FakeDesigner` make narrator voices from a description.

`BASE_MODEL` and `DESIGN_MODEL` are the default settings file's `base_model` and `design_model`,
read on first use. The commands pass the paths from the settings they were given instead.
"""

import array
import math
from collections import namedtuple

from booknar import book, gpu

BASE_MODEL_NAME = "Qwen3-TTS-12Hz-1.7B-Base"
DESIGN_MODEL_NAME = "Qwen3-TTS-12Hz-1.7B-VoiceDesign"
LANGUAGE = "English"
FRAME_RATE = 12.5  # codec frames in a second of audio


def __getattr__(name):
    if name in ("BASE_MODEL", "DESIGN_MODEL"):
        from booknar import settings
        return settings.Settings().get(name.lower())
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# clips: one per text, in order; together: how many texts each model call generated; frames: for each
# clip, the limit on the codec frames of the call that made it.
Generated = namedtuple("Generated", "clips sample_rate together frames")
# hash: the voice's `narrator_hash`; wav: the path of its reference clip; ref_text: the words spoken in it,
# or "" when they are not known.
Voice = namedtuple("Voice", "hash wav ref_text")


def max_frames(texts):
    """The most codec frames one model call for `texts` may generate: 3 s, and 1.5 s for each word of
    the longest text."""
    return math.ceil((3 + 1.5 * max(map(book.word_count, texts))) * FRAME_RATE)


def at_limit(samples, frames, sample_rate):
    """True when a clip of `samples` is within one codec frame of the length of `frames`."""
    return samples >= (frames - 1) * sample_rate / FRAME_RATE


def in_batch_or_singly(items, call, out_of_memory, recover):
    """`call(items)`; if that raises `out_of_memory`, `recover()` and then `call([item])` for each.

    Returns `(clips, together)`.
    """
    try:
        return call(items), len(items)
    except out_of_memory:
        recover()
    return [call([item])[0] for item in items], 1


class QwenEngine:
    """`cap` is `(cap MB, free MB, total MB)`: PyTorch's memory cap and the card's memory when it was set."""

    def __init__(self, model, torch, cap=None):
        self._model = model
        self._torch = torch
        self._prompts = {}  # voice hash to its voice-clone prompt item
        self.cap = cap

    @classmethod
    def load(cls, model_path):
        """Caps PyTorch at the card's free memory, with what this process already holds, less
        `gpu.CAP_MARGIN_MB`, so a batch that does not fit raises OutOfMemoryError instead of spilling
        into system RAM. Then loads the Base model on `cuda:0`. Raises OSError when too little memory
        is free."""
        import torch
        from qwen_tts import Qwen3TTSModel
        mb = 1 << 20
        free, total = (round(b / mb) for b in torch.cuda.mem_get_info(0))
        held = round(torch.cuda.memory_reserved(0) / mb)
        try:
            cap_mb, fraction = gpu.memory_cap(free, total, held_mb=held)
        except ValueError as e:
            raise OSError(str(e)) from None
        torch.cuda.set_per_process_memory_fraction(fraction, 0)
        model = Qwen3TTSModel.from_pretrained(model_path, device_map="cuda:0", dtype=torch.bfloat16,
                                              attn_implementation="sdpa")
        return cls(model, torch, cap=(cap_mb, free, total))

    def prompt(self, voice):
        """The voice-clone prompt item for `voice`, built from its clip on first use and kept. A voice
        with no words is cloned from its speaker embedding alone (`x_vector_only_mode`)."""
        if voice.hash not in self._prompts:
            import soundfile as sf
            audio, sr = sf.read(voice.wav, dtype="float32")
            (self._prompts[voice.hash],) = self._model.create_voice_clone_prompt(
                ref_audio=(audio, sr), ref_text=voice.ref_text or None, x_vector_only_mode=not voice.ref_text)
        return self._prompts[voice.hash]

    def generate(self, texts, seed, voices):
        torch = self._torch
        rates = set()
        frames = []
        items = list(zip(texts, [self.prompt(v) for v in voices], strict=True))

        def call(group):
            spoken = [t for t, _ in group]
            limit = max_frames(spoken)
            wavs, sr = self._model.generate_voice_clone(
                text=spoken, language=[LANGUAGE] * len(group),
                voice_clone_prompt=[p for _, p in group], max_new_tokens=limit)
            frames.extend([limit] * len(group))
            rates.add(sr)
            return wavs

        def recover():
            torch.cuda.empty_cache()
            torch.manual_seed(seed)

        torch.cuda.reset_peak_memory_stats()
        torch.manual_seed(seed)
        clips, together = in_batch_or_singly(items, call, torch.OutOfMemoryError, recover)
        if len(rates) != 1:
            raise RuntimeError(f"the model returned sample rates {sorted(rates)}")
        return Generated(clips, rates.pop(), together, frames)

    def memory(self):
        """PyTorch's peak allocated and reserved memory since the last `generate` began, and the card's
        memory in use now (omitted when `nvidia-smi` cannot be read)."""
        mb = 1 << 20
        figures = {"allocated_mb": round(self._torch.cuda.max_memory_allocated() / mb),
                   "reserved_mb": round(self._torch.cuda.max_memory_reserved() / mb)}
        try:
            figures["gpu_used_mb"] = gpu.memory()[1]
        except OSError:
            pass
        return figures


class QwenDesigner:
    """The VoiceDesign model: one clip per call, `design(line, description, language, seed)`
    returning `(clip, sample_rate)`."""

    def __init__(self, model, torch):
        self._model = model
        self._torch = torch

    @classmethod
    def load(cls, model_path):
        """Loads the VoiceDesign model on `cuda:0`."""
        import torch
        from qwen_tts import Qwen3TTSModel
        model = Qwen3TTSModel.from_pretrained(model_path, device_map="cuda:0", dtype=torch.bfloat16,
                                              attn_implementation="sdpa")
        return cls(model, torch)

    def design(self, line, description, language, seed):
        self._torch.manual_seed(seed)
        wavs, sr = self._model.generate_voice_design(text=line, language=language, instruct=description)
        return wavs[0], sr

    def memory(self):
        """PyTorch's peak allocated and reserved memory in MB since the model was loaded."""
        mb = 1 << 20
        return {"allocated_mb": round(self._torch.cuda.max_memory_allocated() / mb),
                "reserved_mb": round(self._torch.cuda.max_memory_reserved() / mb)}


class FakeDesigner:
    """Silence, `seconds_per_word` long per word of the line, with a first sample that differs by seed.
    Records each call as `(line, description, language, seed)` in `calls`."""

    def __init__(self, sample_rate=24000, seconds_per_word=0.4):
        self.sample_rate = sample_rate
        self.seconds_per_word = seconds_per_word
        self.calls = []

    def design(self, line, description, language, seed):
        self.calls.append((line, description, language, seed))
        clip = array.array("f", bytes(4 * round(len(line.split()) * self.seconds_per_word * self.sample_rate)))
        clip[0] = (seed % 1000 + 1) / 1000
        return clip, self.sample_rate

    def memory(self):
        return {}


class FakeEngine:
    """Silence, `seconds_per_word` long per word. Records each call as `(texts, seed)` in `calls`, and
    the hashes of its voices, in order, in `voices`."""

    def __init__(self, sample_rate=24000, seconds_per_word=0.01):
        self.sample_rate = sample_rate
        self.seconds_per_word = seconds_per_word
        self.calls = []
        self.voices = []

    def generate(self, texts, seed, voices):
        texts, voices = list(texts), list(voices)
        if len(voices) != len(texts):
            raise ValueError(f"{len(texts)} texts but {len(voices)} voices")
        self.calls.append((texts, seed))
        self.voices.append([v.hash for v in voices])
        clips = [array.array("f", bytes(4 * round(len(t.split()) * self.seconds_per_word * self.sample_rate)))
                 for t in texts]
        return Generated(clips, self.sample_rate, len(texts), [max_frames(texts)] * len(texts))

    def memory(self):
        return {}
