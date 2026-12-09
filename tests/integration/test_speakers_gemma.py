"""Loads Gemma 4 in NF4 from a data folder that `setup --llm` filled, and answers one short prompt.

The data folder is `BOOKNAR_DATA`, else the repository. The model loads in a child Python started
with `-S`, whose only packages are the two runtimes on `runtime.llm_path`, so a package missing from
`installer/requirements-llm.txt` fails here.
"""

import json
import os
import subprocess
import sys
import unittest

from booknar import guard, runtime, settings

DATA = os.path.abspath(os.environ.get("BOOKNAR_DATA", settings.REPO))
CHILD = r"""
import json, os, sys
sys.path[:0] = json.loads(sys.argv[1])
import torch, transformers
import transformers.modeling_utils as loading

# The warm-up reserves memory for the unquantized size.
loading.caching_allocator_warmup = lambda *args, **kwargs: None
folder = sys.argv[2]
quantization = transformers.BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                               bnb_4bit_compute_dtype=torch.bfloat16)
tokenizer = transformers.AutoTokenizer.from_pretrained(folder)
model = transformers.AutoModelForCausalLM.from_pretrained(folder, device_map="cuda:0", dtype=torch.bfloat16,
                                                          quantization_config=quantization)
loaded_mb = torch.cuda.memory_allocated() >> 20
prompt = tokenizer.apply_chat_template(
    [{"role": "user", "content": "What is the capital of France? Answer with one word."}],
    tokenize=False, add_generation_prompt=True)
inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to("cuda:0")
with torch.inference_mode():
    output = model.generate(**inputs, max_new_tokens=16, do_sample=False)
answer = tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
print(json.dumps({"answer": answer, "loaded_allocated_mb": loaded_mb,
                  "peak_allocated_mb": torch.cuda.max_memory_allocated() >> 20,
                  "transformers": [transformers.__version__, transformers.__file__],
                  "torch": [torch.__version__, torch.__file__]}))
"""


class GemmaSpeakersModel(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        if runtime.pending(DATA, llm_requirements=runtime.REQUIREMENTS_LLM):
            self.skipTest(f"{DATA}: setup --llm has steps to run")

    def test_gemma_loads_in_nf4_from_the_llm_runtime_and_answers_a_short_prompt(self):
        folder = settings.Settings(os.path.join(DATA, runtime.SETTINGS)).speakers_model
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
        env.update(runtime.LLM_ENV, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", HF_HUB_OFFLINE="1",
                   HF_HOME=os.path.join(DATA, runtime.HF_HOME))
        r = subprocess.run([sys.executable, "-B", "-S", "-c", CHILD, json.dumps(runtime.llm_path(DATA)), folder],
                           env=env, capture_output=True, text=True, encoding="utf-8", timeout=1800)
        self.assertEqual(r.returncode, 0, r.stderr[-4000:])
        result = json.loads(r.stdout.strip().splitlines()[-1])
        print(f"\nGemma: {result}", file=sys.stderr)
        llm, narration = runtime.llm_path(DATA)
        self.assertEqual(result["transformers"][0], "5.27.0")
        self.assertTrue(result["transformers"][1].startswith(llm))
        self.assertTrue(result["torch"][1].startswith(narration))
        self.assertIn("paris", result["answer"].lower())
        self.assertLess(result["peak_allocated_mb"], 10_000)


if __name__ == "__main__":
    unittest.main()
