"""Unit tests for dependency-free coder and persona training helpers."""

import ast
import importlib.util
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path("training/hf-jobs/train_eval_coder_lora.py")
PERSONA_SCRIPT = Path("training/hf-jobs/train_persona_lora.py")


def _helper(name: str):
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    node = next(
        item for item in tree.body if isinstance(item, ast.FunctionDef) and item.name == name
    )
    module = ast.Module(body=[node], type_ignores=[])
    namespace = {"ast": ast, "re": __import__("re")}
    exec(compile(module, str(SCRIPT), "exec"), namespace)  # noqa: S102
    return namespace[name]


def _load_script(monkeypatch, path: Path, name: str):
    stubs = {
        "torch": ("bfloat16", "float16", "no_grad"),
        "datasets": ("Dataset", "DatasetDict", "load_dataset"),
        "huggingface_hub": ("HfApi",),
        "peft": ("LoraConfig",),
        "transformers": ("AutoModelForCausalLM", "AutoTokenizer", "BitsAndBytesConfig"),
        "trl": ("SFTConfig", "SFTTrainer"),
    }
    for mod_name, attrs in stubs.items():
        mod = types.ModuleType(mod_name)
        for attr in attrs:
            setattr(mod, attr, object())
        monkeypatch.setitem(sys.modules, mod_name, mod)
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_extract_python_prefers_fenced_code() -> None:
    extract_python = _helper("_extract_python")

    assert extract_python("Explanation\n```python\ndef answer():\n    return 42\n```") == (
        "def answer():\n    return 42"
    )


def test_python_compiles_accepts_valid_fenced_code() -> None:
    extract_python = _helper("_extract_python")
    python_compiles = _helper("_python_compiles")
    python_compiles.__globals__["_extract_python"] = extract_python

    assert python_compiles("```python\ndef add(a, b):\n    return a + b\n```") is True
    assert python_compiles("def broken(:\n    pass") is False


@pytest.mark.parametrize("script_path", [SCRIPT, PERSONA_SCRIPT])
@pytest.mark.parametrize(
    ("env_vars", "match"),
    [
        ({"BASE_MODEL": "other/model"}, "40-char"),
        ({"BASE_MODEL": "other/model", "BASE_MODEL_REVISION": "main"}, "40-char"),
        ({"BASE_MODEL": "other/model", "BASE_MODEL_REVISION": "deadbeef"}, "40-char"),
        ({"DATASET_REVISION": "main"}, "40-char"),
    ],
)
def test_training_scripts_reject_unpinned_or_non_sha_hub_overrides(
    monkeypatch, script_path: Path, env_vars: dict[str, str], match: str
) -> None:
    for key in ("BASE_MODEL", "BASE_MODEL_REVISION", "DATASET_ID", "DATASET_REVISION"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env_vars.items():
        monkeypatch.setenv(key, value)

    mod = _load_script(monkeypatch, script_path, f"sec38_{script_path.stem}")
    with pytest.raises(SystemExit, match=match):
        mod.main()


@pytest.mark.parametrize("script_path", [SCRIPT, PERSONA_SCRIPT])
def test_training_scripts_validate_local_dir_and_optional_dataset_sha(
    monkeypatch, tmp_path: Path, script_path: Path
) -> None:
    for key in ("BASE_MODEL", "BASE_MODEL_REVISION", "DATASET_ID", "DATASET_REVISION"):
        monkeypatch.delenv(key, raising=False)
    local_dir = tmp_path / "local-model"
    local_dir.mkdir()
    sha = "c" * 40

    mod = _load_script(monkeypatch, script_path, f"sec38_ok_{script_path.stem}")
    assert (
        mod._validate_hub_revision(str(local_dir), None, label="base model", required=True) is None
    )
    assert mod._validate_hub_revision("other/model", sha, label="base model", required=True) == sha
    assert mod._validate_hub_revision("other/ds", None, label="dataset", required=False) is None
    assert mod._validate_hub_revision("other/ds", sha, label="dataset", required=False) == sha
