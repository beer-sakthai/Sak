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


_TEST_SHA = "a" * 40


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], "pinned"),
        (["--revision", _TEST_SHA], _TEST_SHA),
        (["--model", "other/model", "--revision", _TEST_SHA], _TEST_SHA),
    ],
)
def test_model_and_tokenizer_load_at_the_same_pinned_revision(
    runner, tmp_path, fake_ml_stack, monkeypatch, argv, expected
):
    """The default model is pinned to a commit; Hub overrides require a 40-char SHA."""
    seen = []
    transformers = sys.modules["transformers"]
    for name in ("AutoTokenizer", "AutoModelForCausalLM"):
        auto = getattr(transformers, name)
        real = auto.from_pretrained
        monkeypatch.setattr(
            auto,
            "from_pretrained",
            lambda *a, _real=real, **k: seen.append(k.get("revision")) or _real(*a, **k),
        )
    monkeypatch.setattr(runner, "DEFAULT_MODEL", runner.PINNED_MODEL)
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys, "argv", ["eval_v13_suite.py", "--out", str(out), "--limit", "1", *argv]
    )
    runner.main()

    want = runner.PINNED_REVISION if expected == "pinned" else expected
    assert seen == [want, want]
    assert len(runner.PINNED_REVISION) == 40


@pytest.mark.parametrize(
    "argv",
    [
        ["--model", "other/model"],
        ["--revision", "main"],
        ["--revision", "abc123"],
        ["--model", "other/model", "--revision", "z" * 40],
        ["--model", "other/model", "--revision", "a" * 39],
    ],
)
def test_hub_model_without_valid_40_char_sha_fails_closed(
    runner, tmp_path, fake_ml_stack, monkeypatch, argv
):
    """SEC-38: Hub model overrides without a 40-char hex SHA fail closed before loading."""
    loaded = []
    transformers = sys.modules["transformers"]
    for name in ("AutoTokenizer", "AutoModelForCausalLM"):
        monkeypatch.setattr(
            getattr(transformers, name),
            "from_pretrained",
            lambda *a, _name=name, **k: loaded.append(_name),
        )
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys, "argv", ["eval_v13_suite.py", "--out", str(out), "--limit", "1", *argv]
    )
    with pytest.raises(SystemExit, match="40-char"):
        runner.main()
    assert loaded == []


def test_local_model_directory_is_allowed_without_revision(
    runner, tmp_path, fake_ml_stack, monkeypatch
):
    """SEC-38: existing local model directories do not require a Hub commit SHA."""
    local_dir = tmp_path / "local-model"
    local_dir.mkdir()
    seen = []
    transformers = sys.modules["transformers"]
    for name in ("AutoTokenizer", "AutoModelForCausalLM"):
        auto = getattr(transformers, name)
        real = auto.from_pretrained
        monkeypatch.setattr(
            auto,
            "from_pretrained",
            lambda *a, _real=real, **k: seen.append(k.get("revision")) or _real(*a, **k),
        )
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["eval_v13_suite.py", "--model", str(local_dir), "--out", str(out), "--limit", "1"],
    )
    runner.main()
    assert seen == [None, None]


def _seed_partial_report(path, model, rubric, prediction="already scored"):
    """Write a one-case checkpoint, the shape a killed run leaves behind."""
    first = TOOL_CALL_V13_SUITE[0]
    report = {
        "model": model,
        "total_cases": len(TOOL_CALL_V13_SUITE),
        "partial": True,
        "results": [
            {
                "category": first.get("category", "unknown"),
                "prompt": str(first["prompt"]),
                "expected": first.get("expected"),
                "prediction": prediction,
                "error": None,
                "score": 0.5,
                "schema_valid": True,
                "tool_name_match": False,
                "arguments_exact": False,
                "route_correct": True,
            }
        ],
    }
    if rubric is not None:
        report["rubric_version"] = rubric
    path.write_text(json.dumps(report), encoding="utf-8")
    return report


def test_resume_refuses_a_checkpoint_from_another_model(
    runner, tmp_path, fake_ml_stack, monkeypatch
):
    """Resuming across models would label one model's predictions as another's."""
    out = tmp_path / "report.json"
    _seed_partial_report(out, "Nanthasit/sakthai-context-0.5b-merged-v3", runner.RUBRIC_VERSION)
    before = out.read_text(encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--resume",
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runner.main()

    assert "different model" in str(excinfo.value).lower()
    # The checkpoint is left exactly as it was: no partial write, no relabel.
    assert out.read_text(encoding="utf-8") == before


def test_resume_refuses_a_checkpoint_from_another_rubric(
    runner, tmp_path, fake_ml_stack, monkeypatch
):
    """Scores produced under an older formula must not be reused verbatim."""
    out = tmp_path / "report.json"
    _seed_partial_report(out, "fake", "v13.0")
    before = out.read_text(encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--resume",
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runner.main()

    assert "rubric" in str(excinfo.value).lower()
    assert out.read_text(encoding="utf-8") == before


def test_resume_refuses_an_unversioned_checkpoint(runner, tmp_path, fake_ml_stack, monkeypatch):
    """A checkpoint with no rubric stamp cannot be proven to match the current one."""
    out = tmp_path / "report.json"
    _seed_partial_report(out, "fake", None)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--resume",
        ],
    )
    with pytest.raises(SystemExit, match="rubric"):
        runner.main()


def test_resume_adopts_an_unversioned_checkpoint_when_asked(
    runner, tmp_path, fake_ml_stack, monkeypatch
):
    """--adopt-unversioned is the explicit opt-in for a pre-versioning run."""
    out = tmp_path / "report.json"
    _seed_partial_report(out, "fake", None)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--resume",
            "--adopt-unversioned",
        ],
    )
    runner.main()

    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["rubric_version"] == runner.RUBRIC_VERSION
    assert report["partial"] is False


def test_every_checkpoint_records_the_model_and_rubric(
    runner, tmp_path, fake_ml_stack, monkeypatch
):
    """A checkpoint that names neither model nor rubric can be resumed by mistake."""
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--limit",
            "2",
        ],
    )
    writes: list[dict] = []
    monkeypatch.setattr(runner, "write_v13_report", lambda report, path: writes.append(report))
    runner.main()

    for checkpoint in writes:
        assert checkpoint["model"] == "fake"
        assert checkpoint["rubric_version"] == runner.RUBRIC_VERSION


def test_rescore_writes_a_new_file_and_keeps_the_source(runner, tmp_path):
    """Re-scoring must never destroy the run it graded."""
    case = TOOL_CALL_V13_SUITE[0]
    out = tmp_path / "report.json"
    out.write_text(
        json.dumps(
            {
                "model": "test-model",
                "provider": "hf-jobs",
                "partial": False,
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
    before = out.read_text(encoding="utf-8")

    summary = runner.rescore_report(out)

    assert out.read_text(encoding="utf-8") == before, "the source report must be untouched"
    target = tmp_path / "report.rescored.json"
    assert target.is_file()
    rescored = json.loads(target.read_text(encoding="utf-8"))
    # Provenance that is not part of the summary survives.
    assert rescored["provider"] == "hf-jobs"
    assert rescored["model"] == "test-model"
    assert summary["rubric_version"] == runner.RUBRIC_VERSION


def test_rescore_preserves_unknown_report_keys(runner, tmp_path):
    """Fields another tool wrote must not vanish because this one re-summarised."""
    case = TOOL_CALL_V13_SUITE[0]
    out = tmp_path / "report.json"
    out.write_text(
        json.dumps(
            {
                "model": "m",
                "partial": True,
                "custom": {"kept": True},
                "results": [
                    {
                        "category": case.get("category", "unknown"),
                        "prompt": str(case["prompt"]),
                        "expected": case.get("expected"),
                        "prediction": "",
                        "error": None,
                        "score": 0.0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    runner.rescore_report(out)
    rescored = json.loads((tmp_path / "report.rescored.json").read_text(encoding="utf-8"))
    assert rescored["custom"] == {"kept": True}


def test_resume_skips_cases_already_scored(runner, tmp_path, fake_ml_stack, monkeypatch):
    """A resumed run must not regenerate the cases the previous run finished."""
    out = tmp_path / "report.json"
    _seed_partial_report(out, "fake", runner.RUBRIC_VERSION)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--resume",
        ],
    )
    runner.main()

    report = json.loads(out.read_text(encoding="utf-8"))
    assert len(report["results"]) == len(TOOL_CALL_V13_SUITE)
    first_prompt = str(TOOL_CALL_V13_SUITE[0]["prompt"])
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
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--resume",
            "--limit",
            "2",
        ],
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


def _write_single_case_report(path, prediction, *, rubric_version="v13.1"):
    case = TOOL_CALL_V13_SUITE[0]
    row = {
        "category": case.get("category", "unknown"),
        "prompt": str(case["prompt"]),
        "expected": case.get("expected"),
        "prediction": prediction,
        "error": None,
        "score": 0.0,
    }
    report = {
        "model": "test-model",
        "rubric_version": rubric_version,
        "results": [row],
    }
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def test_rescore_with_baseline_passes_when_candidate_improves(
    runner, tmp_path, monkeypatch, capsys
):
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps(
            {
                "model": "base-model",
                "rubric_version": runner.RUBRIC_VERSION,
                "mean_score": 0.2,
                "schema_valid_rate": 0.5,
                "by_category": {
                    TOOL_CALL_V13_SUITE[0]["category"]: {"total": 1, "mean_score": 0.2}
                },
            }
        ),
        encoding="utf-8",
    )
    cand_path = _write_single_case_report(
        tmp_path / "candidate.json",
        _call_text("get_weather", {"location": "Bangkok"}),
        rubric_version=runner.RUBRIC_VERSION,
    )
    rescored_out = tmp_path / "rescored.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--rescore",
            "--out",
            str(cand_path),
            "--rescore-out",
            str(rescored_out),
            "--baseline",
            str(baseline_path),
            "--target-categories",
            TOOL_CALL_V13_SUITE[0]["category"],
            "--min-gain",
            "0.1",
        ],
    )
    runner.main()

    out_text = capsys.readouterr().out
    assert "SakThai v13 Baseline Comparison (PASS)" in out_text
    saved = json.loads(rescored_out.read_text(encoding="utf-8"))
    assert saved["comparison"]["passed"] is True


def test_rescore_with_baseline_exits_nonzero_on_regression(runner, tmp_path, monkeypatch, capsys):
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps(
            {
                "model": "base-model",
                "rubric_version": runner.RUBRIC_VERSION,
                "mean_score": 1.0,
                "schema_valid_rate": 1.0,
                "by_category": {
                    TOOL_CALL_V13_SUITE[0]["category"]: {"total": 1, "mean_score": 1.0}
                },
            }
        ),
        encoding="utf-8",
    )
    cand_path = _write_single_case_report(
        tmp_path / "candidate.json",
        "wrong answer",
        rubric_version=runner.RUBRIC_VERSION,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--rescore",
            "--out",
            str(cand_path),
            "--baseline",
            str(baseline_path),
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runner.main()

    assert excinfo.value.code == 1
    out_text = capsys.readouterr().out
    assert "SakThai v13 Baseline Comparison (FAIL)" in out_text


def test_normal_run_with_baseline_exits_nonzero_when_comparison_fails(
    runner, tmp_path, fake_ml_stack, monkeypatch, capsys
):
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps(
            {
                "model": "base-model",
                "rubric_version": runner.RUBRIC_VERSION,
                "mean_score": 1.0,
                "schema_valid_rate": 1.0,
                "by_category": {
                    TOOL_CALL_V13_SUITE[0]["category"]: {"total": 1, "mean_score": 1.0}
                },
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--limit",
            "1",
            "--baseline",
            str(baseline_path),
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runner.main()

    assert excinfo.value.code == 1
    out_text = capsys.readouterr().out
    assert "SakThai v13 Baseline Comparison (FAIL)" in out_text
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["comparison"]["passed"] is False


def test_baseline_rejects_unreadable_or_non_object_file(runner, tmp_path, monkeypatch):
    cand_path = _write_single_case_report(
        tmp_path / "candidate.json",
        _call_text("get_weather", {"location": "Bangkok"}),
    )
    missing = tmp_path / "missing.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["eval_v13_suite.py", "--rescore", "--out", str(cand_path), "--baseline", str(missing)],
    )
    with pytest.raises(SystemExit, match="Could not read baseline report"):
        runner.main()

    not_obj = tmp_path / "list.json"
    not_obj.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["eval_v13_suite.py", "--rescore", "--out", str(cand_path), "--baseline", str(not_obj)],
    )
    with pytest.raises(SystemExit, match="must be a JSON object"):
        runner.main()


def test_baseline_and_flag_validation_happens_before_model_load_or_rescore_write(
    runner, tmp_path, fake_ml_stack, monkeypatch
):
    """Bad flags or missing baseline must fail before loading a model or writing rescored output."""
    transformers = sys.modules["transformers"]
    loaded: list[str] = []
    monkeypatch.setattr(
        transformers.AutoModelForCausalLM,
        "from_pretrained",
        lambda *a, **k: loaded.append("model"),
    )
    monkeypatch.setattr(
        transformers.AutoTokenizer,
        "from_pretrained",
        lambda *a, **k: loaded.append("tokenizer"),
    )

    missing = tmp_path / "missing-baseline.json"
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["eval_v13_suite.py", "--model", "fake", "--out", str(out), "--baseline", str(missing)],
    )
    with pytest.raises(SystemExit, match="Could not read baseline report"):
        runner.main()
    assert loaded == []

    # Rescore must not write --rescore-out when --baseline is unreadable.
    cand_path = _write_single_case_report(
        tmp_path / "candidate.json",
        _call_text("get_weather", {"location": "Bangkok"}),
    )
    rescored_out = tmp_path / "should-not-exist.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--rescore",
            "--out",
            str(cand_path),
            "--rescore-out",
            str(rescored_out),
            "--baseline",
            str(missing),
        ],
    )
    with pytest.raises(SystemExit, match="Could not read baseline report"):
        runner.main()
    assert not rescored_out.exists()


@pytest.mark.parametrize(
    "bad_args",
    [
        ["--min-mean", "nan"],
        ["--min-mean", "-0.1"],
        ["--min-mean", "1.5"],
        ["--min-gain", "nan"],
        ["--min-gain", "-0.2"],
        ["--min-gain", "1.2"],
        ["--min-category", "bogus=0.5"],
        ["--target-categories", "bogus"],
        ["--target-categories", " , "],
    ],
)
def test_invalid_cli_gate_and_comparison_flags_exit_2_before_work(
    runner, tmp_path, monkeypatch, bad_args
):
    cand_path = _write_single_case_report(
        tmp_path / "candidate.json",
        _call_text("get_weather", {"location": "Bangkok"}),
    )
    rescored_out = tmp_path / "rescored.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--rescore",
            "--out",
            str(cand_path),
            "--rescore-out",
            str(rescored_out),
            *bad_args,
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runner.main()
    assert excinfo.value.code == 2
    assert not rescored_out.exists()


def test_rescore_enforce_gate_fails_and_passes(runner, tmp_path, monkeypatch, capsys):
    bad_cand = _write_single_case_report(tmp_path / "bad.json", "wrong answer")
    bad_out = tmp_path / "bad.rescored.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--rescore",
            "--out",
            str(bad_cand),
            "--rescore-out",
            str(bad_out),
            "--enforce-gate",
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runner.main()
    assert excinfo.value.code == 1
    assert "## Gate Failures" in capsys.readouterr().out
    saved_bad = json.loads(bad_out.read_text(encoding="utf-8"))
    assert saved_bad["gate"]["passed"] is False

    good_cand = _write_single_case_report(
        tmp_path / "good.json",
        _call_text("get_weather", {"location": "Bangkok"}),
    )
    good_out = tmp_path / "good.rescored.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--rescore",
            "--out",
            str(good_cand),
            "--rescore-out",
            str(good_out),
            "--enforce-gate",
            "--min-mean",
            "0.8",
            "--min-category",
            "single_call=0.8",
        ],
    )
    runner.main()
    saved_good = json.loads(good_out.read_text(encoding="utf-8"))
    assert saved_good["gate"]["passed"] is True


def test_normal_run_records_gate_and_enforces_when_requested(
    runner, tmp_path, fake_ml_stack, monkeypatch, capsys
):
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--model",
            "fake",
            "--revision",
            _TEST_SHA,
            "--out",
            str(out),
            "--limit",
            "1",
            "--enforce-gate",
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runner.main()
    assert excinfo.value.code == 1
    assert "## Gate Failures" in capsys.readouterr().out
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["gate"]["passed"] is False


def test_rescore_cli_writes_report_only_once_with_gate_and_comparison(
    runner, tmp_path, monkeypatch
):
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps(
            {
                "model": "base-model",
                "rubric_version": runner.RUBRIC_VERSION,
                "mean_score": 0.2,
                "schema_valid_rate": 0.5,
                "by_category": {
                    TOOL_CALL_V13_SUITE[0]["category"]: {"total": 1, "mean_score": 0.2}
                },
            }
        ),
        encoding="utf-8",
    )
    cand_path = _write_single_case_report(
        tmp_path / "candidate.json",
        _call_text("get_weather", {"location": "Bangkok"}),
        rubric_version=runner.RUBRIC_VERSION,
    )
    rescored_out = tmp_path / "rescored.json"

    real_write = runner.write_v13_report
    writes: list[tuple[dict, Path]] = []

    def _counting_write(report, path):
        writes.append((dict(report), path))
        return real_write(report, path)

    monkeypatch.setattr(runner, "write_v13_report", _counting_write)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "eval_v13_suite.py",
            "--rescore",
            "--out",
            str(cand_path),
            "--rescore-out",
            str(rescored_out),
            "--baseline",
            str(baseline_path),
            "--target-categories",
            TOOL_CALL_V13_SUITE[0]["category"],
            "--enforce-gate",
        ],
    )
    runner.main()

    assert len(writes) == 1
    written_report, written_path = writes[0]
    assert written_path == rescored_out
    assert "gate" in written_report
    assert "comparison" in written_report
    assert written_report["gate"]["passed"] is True
    assert written_report["comparison"]["passed"] is True
