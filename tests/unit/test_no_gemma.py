"""What a card that can narrate but cannot run Gemma is refused."""

import json
import os
import unittest

from booknar import cast, gpu, jobs, runtime, settings, web
from tests.unit.test_no_card import Books, answers, call, snapshot
from tests.unit.test_jobs import write_book
from tests.unit.test_runtime import FakeRun, SetupCase
from tests.unit.test_web import FakeRunner


def card(memory_mb):
    return f"NVIDIA GeForce RTX 3070, 596.21, 8.6, {memory_mb}\n"


REASON = "NVIDIA GeForce RTX 3070 has 8,192 MB of memory; Gemma needs 12,600 MB"


class CardCheck(unittest.TestCase):
    def test_a_card_below_gemmas_memory_can_narrate_but_not_run_gemma(self):
        for memory in (8192, 12288):
            with self.subTest(memory=memory):
                narration, gemma = runtime.serve_refusals(answers(card(memory)))
                self.assertIsNone(narration)
                self.assertIn(f"{memory:,} MB", gemma)
                self.assertIn(f"{gpu.SPEAKERS_FREE_MB:,} MB", gemma)

    def test_a_16_gb_card_can_narrate_and_run_gemma(self):
        self.assertEqual(runtime.serve_refusals(answers(card(16303))), (None, None))


class LlmSetup(SetupCase):
    def setUp(self):
        super().setUp()
        self.llm = os.path.join(self.tmp.name, "requirements-llm.txt")
        with open(self.llm, "w", encoding="utf-8") as f:
            f.write("transformers==5 --hash=sha256:" + "c" * 64 + "\n")

    def test_llm_setup_on_an_8_gb_card_is_refused_before_any_step(self):
        message = self.refusal(FakeRun(card=card(8192)), llm_requirements=self.llm,
                               pip_wheel=lambda: self.fail("the pip wheel was read"))
        self.assertEqual(message, REASON)

    def test_setup_without_llm_on_an_8_gb_card_goes_ahead(self):
        run = FakeRun(card=card(8192))
        self.assertEqual(self.setup(run), 0)
        self.assertIn("pip", run.kinds())


class Refused(Books):
    def setUp(self):
        super().setUp()
        self.runner = FakeRunner(jobs.Queue(self.root))

    def api(self, **kwargs):
        return web.Api(self.runner, card={"able": True, "reason": None},
                       gemma={"able": False, "reason": REASON}, **kwargs)

    def assert_refused(self, api):
        before = snapshot(self.root)
        design = {"book": "moby-dick", "ref_text": "a line", "language": "English"}
        for path, body in (("/api/speakers/moby-dick/find", {"confirm": True}),
                           ("/api/speakers/moby-dick/voices", {"names": ["Ahab"]}),
                           ("/api/voice/design", design),
                           ("/api/voice/design", dict(design, description="  "))):
            with self.subTest(path=path, body=body):
                self.assertEqual(call(api, "POST", path, body), (409, REASON + "\n"))
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(self.runner.calls, [])

    def test_status_gives_the_reason(self):
        self.assertEqual(call(self.api(), "GET", "/api/status")[1]["gemma"], {"able": False, "reason": REASON})

    def test_finding_speakers_making_voices_and_an_undescribed_design_are_409_and_change_nothing(self):
        self.assert_refused(self.api())

    def test_they_are_refused_with_speakers_setup_set_too(self):
        path = os.path.join(os.path.dirname(self.root), "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"speakers_setup": os.path.dirname(self.root)}, f)
        self.assert_refused(self.api(config=settings.Settings(path)))

    def test_a_design_with_a_typed_description_is_queued(self):
        status, _ = call(self.api(), "POST", "/api/voice/design",
                         {"book": "moby-dick", "description": "low", "ref_text": "a line", "language": "English"})
        self.assertEqual(status, 201)


class Queued(Books):
    def setUp(self):
        super().setUp()
        cast.set_speakers(self.book, True)

    def test_narrating_a_book_with_speakers_on_queues_no_speakers_job(self):
        queue = jobs.Queue(self.root, gemma=False)
        queue.add("moby-dick")
        self.assertEqual([jobs.kind(j) for j in queue.jobs()], [jobs.NARRATE])

    def test_queued_gemma_jobs_stay_in_the_file_and_the_narration_behind_them_is_first(self):
        able = jobs.Queue(self.root)
        able.add("moby-dick")
        able.add_design("moby-dick", "", "a line", "English")
        queue = jobs.Queue(self.root, gemma=False)
        self.assertEqual(jobs.kind(queue.first()), jobs.NARRATE)
        self.assertEqual(len(queue.jobs()), 1)
        queue.set_running(True)
        self.assertEqual(len(jobs.Queue(self.root).jobs()), 3)

    def test_a_job_moves_among_the_listed_jobs(self):
        write_book(os.path.join(self.root, "other"))
        able = jobs.Queue(self.root)
        able.add("moby-dick")
        able.add("other")
        queue = jobs.Queue(self.root, gemma=False)
        queue.move(queue.jobs()[1]["id"], 0)
        self.assertEqual([j["book"] for j in queue.jobs()], ["other", "moby-dick"])


if __name__ == "__main__":
    unittest.main()
