"""Tests for the v13 suite runner: resume checkpointing and offline re-scoring.

The runner lives at ``training/serving/eval_v13_suite.py`` and is loaded by
path — it is a PEP 723 script, not an importable package module.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE  # noqa: E402

_RUNNER = Path(__file__).resolve().parents[1] / "training" / "serving" / "eval_v13_suite.py"


def _load_runner():
    """Import the runner script by path, without needing torch installed."""
    spec = importlib.util.spec_from_file_location("sakthai_eval_v13_suite", _RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner():
    return _load_runner()


def _call_text(name, arguments):
    return (
        "<tool_call>\n"
        + json.dumps({"name": name, "arguments": arguments}, ensure_ascii=False)
        + "\n</tool_call>"
    )


def test_runner_imports_without_torch(runner):
    """The script must import in a bare venv so `--rescore` needs no ML stack."""
    assert runner.TOOL_CALL_V13_SUITE is not None
    # A module-level `import torch` would bind the name on the module object.
    assert not hasattr(runner, "torch")
    assert not hasattr(runner, "AutoModelForCausalLM")


def test_rescore_reapplies_the_current_formula_to_stored_predictions(runner, tmp_path):
    """Re-scoring changes the score when the rubric changed, but not the prediction."""
    case = TOOL_CALL_V13_SUITE[0]
    prompt = str(case["prompt"])
    prediction = _call_text("get_weather", {"location": "Bangkok"})

    report = {
        "model": "test-model",
        "total_cases": len(TOOL_CALL_V13_SUITE),
        "results": [
            {
                "category": case.get("category", "unknown"),
                "prompt": prompt,
                "expected": case.get("expected"),
                "prediction": prediction,
                "error": None,
                "score": 0.0,
                "schema_valid": False,
                "tool_name_match": False,
                "arguments_exact": False,
                "route_correct": False,
            }
        ],
    }
    out = tmp_path / "report.json"
    out.write_text(json.dumps(report), encoding="utf-8")

    summary = runner.rescore_report(out)

    assert summary["total_cases"] == 1
    assert summary["model"] == "test-model"
    row = summary["results"][0]
    # The raw prediction survives re-scoring verbatim.
    assert row["prediction"] == prediction
    # The stale score was replaced by one computed from the current rubric.
    assert row["score"] != 0.0
    assert summary["unscored_cases"] == len(TOOL_CALL_V13_SUITE) - 1


def test_rescore_preserves_a_recorded_generation_error(runner, tmp_path):
    """A case that failed to generate keeps its error so the report stays honest."""
    case = TOOL_CALL_V13_SUITE[0]
    out = tmp_path / "report.json"
    out.write_text(
        json.dumps(
            {
                "model": "test-model",
                "results": [
                    {
                        "category": case.get("category", "unknown"),
                        "prompt": str(case["prompt"]),
                        "expected": case.get("expected"),
                        "prediction": "",
                        "error": "RuntimeError: boom",
                        "score": 0.0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    summary = runner.rescore_report(out)
    assert summary["error_count"] == 1
    assert summary["results"][0]["error"] == "RuntimeError: boom"


def test_rescore_is_idempotent(runner, tmp_path):
    """Re-scoring a re-scored report must not drift."""
    case = TOOL_CALL_V13_SUITE[0]
    out = tmp_path / "report.json"
    out.write_text(
        json.dumps(
            {
                "model": "test-model",
                "results": [
                    {
                        "category": case.get("category", "unknown"),
                        "prompt": str(case["prompt"]),
                        "expected": case.get("expected"),
                        "prediction": _call_text("get_weather", {"location": "Bangkok"}),
                        "error": None,
                        "score": 0.0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    first = runner.rescore_report(out)
    second = runner.rescore_report(out)
    assert first["results"][0]["score"] == second["results"][0]["score"]
    assert first["mean_score"] == second["mean_score"]


class _FakeTensor:
    """Just enough of a tensor for the runner's slicing and `.to()` calls."""

    def __init__(self, data):
        self.data = list(data)

    def to(self, device):  # noqa: ARG002 - the fake device is irrelevant
        return self

    @property
    def shape(self):
        return (1, len(self.data))

    def __getitem__(self, key):
        if isinstance(key, slice):
            return _FakeTensor(self.data[key])
        return _FakeTensor([self.data[key]])


class _FakeModel:
    """Records every generation so a test can assert what was NOT re-run."""

    def __init__(self):
        self.device = "cpu"
        self.calls = []

    def eval(self):
        return self

    def generate(self, inputs, **kwargs):  # noqa: ARG002 - fake generation
        self.calls.append(inputs)
        return [_FakeTensor(list(range(8)))]

    def __len__(self):
        return len(self.calls)


class _FakeTokenizer:
    pad_token = None
    eos_token = "</s>"
    pad_token_id = 0
    eos_token_id = 0

    def apply_chat_template(self, messages, **kwargs):  # noqa: ARG002
        return _FakeTensor([0, 1, 2])

    def decode(self, tokens, **kwargs):  # noqa: ARG002
        return "fake completion"


@pytest.fixture
def fake_ml_stack(monkeypatch):
    """Install a fake torch/transformers so `main()` can run without the ML stack."""
    import contextlib
    import types

    torch = types.ModuleType("torch")
    torch.bfloat16 = "bfloat16"
    torch.float32 = "float32"
    torch.float16 = "float16"
    torch.cuda = types.SimpleNamespace(is_available=lambda: False)
    torch.no_grad = contextlib.nullcontext

    transformers = types.ModuleType("transformers")
    model = _FakeModel()
    transformers.AutoModelForCausalLM = types.SimpleNamespace(
        from_pretrained=lambda *a, **k: model  # noqa: ARG005
    )
    transformers.AutoTokenizer = types.SimpleNamespace(
        from_pretrained=lambda *a, **k: _FakeTokenizer()  # noqa: ARG005
    )

    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    return model


def test_resume_skips_cases_already_scored(runner, tmp_path, fake_ml_stack, monkeypatch):
    """A resumed run must not regenerate the cases the previous run finished."""
    out = tmp_path / "report.json"
    first_prompt = str(TOOL_CALL_V13_SUITE[0]["prompt"])
    out.write_text(
        json.dumps(
            {
                "model": "test-model",
                "total_cases": len(TOOL_CALL_V13_SUITE),
                "partial": True,
                "results": [
                    {
                        "category": TOOL_CALL_V13_SUITE[0].get("category", "unknown"),
                        "prompt": first_prompt,
                        "expected": TOOL_CALL_V13_SUITE[0].get("expected"),
                        "prediction": "already scored",
                        "error": None,
                        "score": 0.5,
                        "schema_valid": True,
                        "tool_name_match": False,
                        "arguments_exact": False,
                        "route_correct": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        sys, "argv", ["eval_v13_suite.py", "--model", "fake", "--out", str(out), "--resume"]
    )
    runner.main()

    report = json.loads(out.read_text(encoding="utf-8"))
    assert len(report["results"]) == len(TOOL_CALL_V13_SUITE)
    resumed = next(r for r in report["results"] if r["prompt"] == first_prompt)
    assert resumed["prediction"] == "already scored"
    assert resumed["score"] == 0.5
    # Only the cases that were missing got generated.
    assert len(fake_ml_stack) == len(TOOL_CALL_V13_SUITE) - 1


def test_resume_writes_a_checkpoint_after_every_case(runner, tmp_path, fake_ml_stack, monkeypatch):
    """The checkpoint must land on disk before the run finishes, not after."""
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["eval_v13_suite.py", "--model", "fake", "--out", str(out), "--resume", "--limit", "2"],
    )

    writes: list[str] = []

    def _record(report, path):
        writes.append(json.dumps(report))
        return path

    monkeypatch.setattr(runner, "write_v13_report", _record)
    runner.main()

    assert writes, "the runner must checkpoint as it goes"
    # Two cases were scored, so at least two checkpoint writes happened.
    assert len(writes) >= 2
    checkpoint = json.loads(writes[0])
    assert len(checkpoint["results"]) == 1
    assert checkpoint["partial"] is True


def test_resolve_dtype_defaults_to_float32_on_cpu(runner, monkeypatch):
    import types

    monkeypatch.setattr(runner, "DTYPE", "")
    torch = types.SimpleNamespace(
        float32="float32",
        float16="float16",
        bfloat16="bfloat16",
        cuda=types.SimpleNamespace(is_available=lambda: False),
    )
    assert runner._resolve_dtype(torch) == ("float32", False)


def test_resolve_dtype_honours_the_float16_knob_on_cpu(runner, monkeypatch):
    """A 0.5B model in fp32 needs ~2 GB; small hosts need the halved footprint."""
    import types

    monkeypatch.setattr(runner, "DTYPE", "float16")
    torch = types.SimpleNamespace(
        float32="float32",
        float16="float16",
        bfloat16="bfloat16",
        cuda=types.SimpleNamespace(is_available=lambda: False),
    )
    assert runner._resolve_dtype(torch) == ("float16", False)


def test_resolve_dtype_prefers_bfloat16_and_device_map_on_cuda(runner, monkeypatch):
    import types

    monkeypatch.setattr(runner, "DTYPE", "float16")
    torch = types.SimpleNamespace(
        float32="float32",
        float16="float16",
        bfloat16="bfloat16",
        cuda=types.SimpleNamespace(is_available=lambda: True),
    )
    assert runner._resolve_dtype(torch) == ("bfloat16", True)
