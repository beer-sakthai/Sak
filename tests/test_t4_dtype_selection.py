"""The HF Jobs trainer must pick a dtype the host GPU can actually run.

A T4 is Turing (sm_75). It advertises ``bfloat16`` support to PyTorch but has no
bf16 tensor cores, so a bf16 run there produces NaN losses. The README
documents ``--flavor t4-small`` as a supported target, so the dtype has to come
from the compute capability rather than a hardcoded ``torch.bfloat16``.
"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "training" / "hf-jobs" / "train_toolcalling_lora.py"


class _FakeTorch(types.ModuleType):
    """A torch stand-in carrying only what dtype selection touches."""

    def __init__(self, capability: tuple[int, int] | None) -> None:
        super().__init__("torch")
        self.bfloat16 = "torch.bfloat16"
        self.float16 = "torch.float16"
        self.dtype = "torch.dtype"  # the annotation on compute_dtype()
        self._capability = capability
        self.cuda = types.SimpleNamespace(
            is_available=lambda: capability is not None,
            get_device_capability=lambda: capability,
            # Deliberately absent: torch.cuda.is_bf16_supported() reports True on
            # a T4, so a correct implementation must not consult it.
            is_bf16_supported=self._fail_if_consulted,
        )

    @staticmethod
    def _fail_if_consulted() -> bool:
        raise AssertionError("dtype selection must use compute capability, not is_bf16_supported()")


def _load(monkeypatch, *, capability: tuple[int, int] | None = (7, 5)):
    """Load the standalone training script with its heavy deps stubbed out."""
    stubs = {
        "datasets": ("load_dataset",),
        "peft": ("LoraConfig",),
        "transformers": ("AutoModelForCausalLM", "AutoTokenizer", "BitsAndBytesConfig"),
        "trl": ("SFTConfig", "SFTTrainer"),
    }
    for name, attributes in stubs.items():
        module = types.ModuleType(name)
        for attribute in attributes:
            setattr(module, attribute, object())
        monkeypatch.setitem(sys.modules, name, module)

    fake_torch = _FakeTorch(capability)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    spec = importlib.util.spec_from_file_location("sak_train_toolcalling_lora_dtype", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, fake_torch


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        "SAK_DTYPE",
        "PUSH_TO_HUB",
        "OUTPUT_DIR",
        "BASE_MODEL",
        "BASE_MODEL_REVISION",
        "DATASET_ID",
        "DATASET_REVISION",
    ):
        monkeypatch.delenv(name, raising=False)


def test_turing_t4_runs_fp16(monkeypatch):
    """sm_75 has no bf16 tensor cores, so the documented t4-small flavor needs fp16."""
    module, torch_stub = _load(monkeypatch, capability=(7, 5))

    assert module.compute_dtype() == torch_stub.float16


def test_pascal_runs_fp16(monkeypatch):
    module, torch_stub = _load(monkeypatch, capability=(6, 0))

    assert module.compute_dtype() == torch_stub.float16


@pytest.mark.parametrize("capability", [(8, 0), (8, 6), (8, 9), (9, 0), (10, 0), (12, 0)])
def test_ampere_and_newer_run_bf16(monkeypatch, capability):
    module, torch_stub = _load(monkeypatch, capability=capability)

    assert module.compute_dtype() == torch_stub.bfloat16


@pytest.mark.parametrize("requested", ["", "bf16", "fp16"])
def test_cpu_training_fails_before_loading_artifacts(monkeypatch, requested):
    monkeypatch.setenv("SAK_DTYPE", requested)
    module, _torch_stub = _load(monkeypatch, capability=None)

    with pytest.raises(SystemExit, match="CUDA"):
        module.main()


@pytest.mark.parametrize("requested", ["bf16", "bfloat16", " BF16 "])
def test_override_pins_bf16_on_a_t4(monkeypatch, requested):
    monkeypatch.setenv("SAK_DTYPE", requested)
    module, torch_stub = _load(monkeypatch, capability=(7, 5))

    assert module.compute_dtype() == torch_stub.bfloat16


@pytest.mark.parametrize("requested", ["fp16", "float16", "half"])
def test_override_pins_fp16_on_ampere(monkeypatch, requested):
    monkeypatch.setenv("SAK_DTYPE", requested)
    module, torch_stub = _load(monkeypatch, capability=(8, 0))

    assert module.compute_dtype() == torch_stub.float16


def test_unknown_override_fails_loudly(monkeypatch):
    monkeypatch.setenv("SAK_DTYPE", "float8")

    with pytest.raises(SystemExit, match="SAK_DTYPE='float8'"):
        module, _torch_stub = _load(monkeypatch, capability=(8, 0))
        module.compute_dtype()


def test_the_trainer_passes_the_selected_dtype_to_bitsandbytes_and_sft():
    """Guards the two call sites: a hardcoded torch.bfloat16 regresses the T4 path."""
    source = SCRIPT.read_text(encoding="utf-8")

    assert "bnb_4bit_compute_dtype=torch.bfloat16" not in source
    assert "bf16=True" not in source
    assert "bnb_4bit_compute_dtype=dtype" in source
    assert "bf16=dtype is torch.bfloat16" in source
    assert "fp16=dtype is torch.float16" in source


# --- running without Hub write access -------------------------------------


def test_pushes_to_the_hub_by_default(monkeypatch):
    module, _torch_stub = _load(monkeypatch)

    assert module.PUSH_TO_HUB is True


def test_push_to_hub_can_be_disabled(monkeypatch):
    monkeypatch.setenv("PUSH_TO_HUB", "0")
    module, _torch_stub = _load(monkeypatch)

    assert module.PUSH_TO_HUB is False


def test_output_dir_defaults_to_the_historical_path(monkeypatch):
    module, _torch_stub = _load(monkeypatch)

    assert module.OUTPUT_DIR == "sakthai-toolcalling-output"


def test_output_dir_can_be_relocated(monkeypatch):
    """Kaggle only persists /kaggle/working, so the adapter must go there."""
    monkeypatch.setenv("OUTPUT_DIR", "/kaggle/working/sakthai-lora")
    module, _torch_stub = _load(monkeypatch)

    assert module.OUTPUT_DIR == "/kaggle/working/sakthai-lora"


def test_the_trainer_never_hardcodes_the_hub_push():
    source = SCRIPT.read_text(encoding="utf-8")

    assert "push_to_hub=True" not in source
    assert "push_to_hub=PUSH_TO_HUB" in source


# --- main() end to end, with the heavy collaborators stubbed ---------------


class _Split:
    """A dataset split carrying just what ``main()`` touches."""

    column_names = ["messages", "tools"]

    def __init__(self) -> None:
        self.mapped: list[str] = []

    def map(self, function, remove_columns=None):  # noqa: ANN001, ANN201, ARG002
        self.mapped.append(function.__name__)
        return self

    def __len__(self) -> int:
        return 2

    def __getitem__(self, index: int) -> dict[str, str]:
        return {"text": "rendered example"}


class _RecordingTrainer:
    """SFTTrainer stand-in that records how it was constructed and used."""

    instances: list["_RecordingTrainer"] = []

    def __init__(self, **kwargs) -> None:  # noqa: ANN003
        self.kwargs = kwargs
        self.pushed = 0
        self.trained = False
        _RecordingTrainer.instances.append(self)

    def train(self) -> None:
        self.trained = True

    def save_model(self, output_dir: str) -> None:
        self.saved_to = output_dir

    def push_to_hub(self) -> None:
        self.pushed += 1


def _run_main(monkeypatch, *, capability=(8, 0), push_to_hub: bool = True):
    """Load the script and run ``main()`` against stubbed collaborators."""
    if push_to_hub:
        monkeypatch.setenv("PUSH_TO_HUB", "1")
    else:
        monkeypatch.setenv("PUSH_TO_HUB", "0")
    monkeypatch.setenv("REQUIRE_CANONICAL_DATASET", "0")
    module, torch_stub = _load(monkeypatch, capability=capability)
    _RecordingTrainer.instances = []

    class _Tokenizer:
        pad_token = None
        eos_token = "<eos>"

        def __init__(self) -> None:
            self.pushed: list[tuple[str, bool]] = []

        def apply_chat_template(self, messages, tools=None, **kwargs):  # noqa: ANN001, ANN003, ARG002
            return "rendered"

        def push_to_hub(self, repo: str, private: bool = False) -> None:
            self.pushed.append((repo, private))

    tokenizer = _Tokenizer()

    class _Model:
        class config:  # noqa: N801
            use_cache = True

    captured: dict[str, object] = {}

    def fake_sft_config(**kwargs):  # noqa: ANN003, ANN202
        captured.update(kwargs)
        return types.SimpleNamespace(**kwargs)

    module.AutoTokenizer = types.SimpleNamespace(
        from_pretrained=lambda *a, **k: tokenizer  # noqa: ARG005
    )
    module.AutoModelForCausalLM = types.SimpleNamespace(
        from_pretrained=lambda *a, **k: _Model()  # noqa: ARG005
    )
    module.BitsAndBytesConfig = lambda **kwargs: captured.setdefault("bnb", kwargs)  # noqa: ARG005, E731
    module.load_dataset = lambda *a, **k: {"train": _Split(), "test": _Split()}  # noqa: ARG005
    module.SFTConfig = fake_sft_config
    module.SFTTrainer = _RecordingTrainer
    module.REQUIRE_CANONICAL_DATASET = False
    module.assert_canonical_dataset = lambda ds: None  # noqa: ARG005
    module.LoraConfig = lambda **kwargs: captured.setdefault("lora", kwargs)  # noqa: ARG005

    module.main()
    return captured, tokenizer, torch_stub


def test_main_passes_the_turing_dtype_to_bitsandbytes_and_sft(monkeypatch):
    captured, _tokenizer, torch_stub = _run_main(monkeypatch, capability=(7, 5))

    assert captured["bnb"]["bnb_4bit_compute_dtype"] == torch_stub.float16
    assert captured["fp16"] is True
    assert captured["bf16"] is False
    assert captured["optim"] == "paged_adamw_8bit"


def test_main_passes_the_ampere_dtype_to_bitsandbytes_and_sft(monkeypatch):
    captured, _tokenizer, torch_stub = _run_main(monkeypatch, capability=(8, 0))

    assert captured["bnb"]["bnb_4bit_compute_dtype"] == torch_stub.bfloat16
    assert captured["bf16"] is True
    assert captured["fp16"] is False


def test_main_uploads_both_artifacts_when_push_to_hub_is_enabled(monkeypatch):
    captured, tokenizer, _torch_stub = _run_main(monkeypatch, push_to_hub=True)
    trainer = _RecordingTrainer.instances[-1]

    assert captured["push_to_hub"] is True
    assert trainer.trained is True
    assert trainer.saved_to == captured["output_dir"]
    assert trainer.pushed == 1
    assert tokenizer.pushed and tokenizer.pushed[0][1] is True


def test_main_keeps_the_adapter_local_when_push_to_hub_is_disabled(monkeypatch):
    captured, tokenizer, _torch_stub = _run_main(monkeypatch, push_to_hub=False)
    trainer = _RecordingTrainer.instances[-1]

    assert captured["push_to_hub"] is False
    assert "hub_model_id" not in captured
    assert trainer.pushed == 0
    assert tokenizer.pushed == []


# --- SEC-38: 40-char SHA requirement on Hub overrides ----------------------


@pytest.mark.parametrize(
    ("env_vars", "match"),
    [
        ({"BASE_MODEL": "other/model"}, "40-char"),
        ({"BASE_MODEL": "other/model", "BASE_MODEL_REVISION": "main"}, "40-char"),
        ({"BASE_MODEL": "other/model", "BASE_MODEL_REVISION": "abc123"}, "40-char"),
        ({"DATASET_REVISION": "main"}, "40-char"),
    ],
)
def test_main_rejects_unpinned_or_non_sha_hub_overrides(monkeypatch, env_vars, match):
    for key, value in env_vars.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit, match=match):
        _run_main(monkeypatch, capability=(8, 0), push_to_hub=False)


def test_main_allows_local_base_model_directory_and_pins_dataset_revision(monkeypatch, tmp_path):
    local_dir = tmp_path / "local-base"
    local_dir.mkdir()
    dataset_sha = "b" * 40
    monkeypatch.setenv("BASE_MODEL", str(local_dir))
    monkeypatch.setenv("DATASET_REVISION", dataset_sha)
    monkeypatch.setenv("PUSH_TO_HUB", "0")
    monkeypatch.setenv("REQUIRE_CANONICAL_DATASET", "0")

    module, _torch_stub = _load(monkeypatch, capability=(8, 0))
    _RecordingTrainer.instances = []

    seen: dict[str, object] = {}

    class _Tokenizer:
        pad_token = None
        eos_token = "<eos>"

        def apply_chat_template(self, messages, tools=None, **kwargs):  # noqa: ANN001, ANN003, ARG002
            return "rendered"

    class _Model:
        class config:  # noqa: N801
            use_cache = True

    module.AutoTokenizer = types.SimpleNamespace(
        from_pretrained=lambda *a, **k: (
            seen.setdefault("tok_rev", k.get("revision")) or _Tokenizer()
        )
    )
    module.AutoModelForCausalLM = types.SimpleNamespace(
        from_pretrained=lambda *a, **k: seen.setdefault("model_rev", k.get("revision")) or _Model()
    )
    module.BitsAndBytesConfig = lambda **kwargs: kwargs
    module.load_dataset = lambda *a, **k: (
        seen.setdefault("ds_rev", k.get("revision")),
        {"train": _Split(), "test": _Split()},
    )[1]
    module.SFTConfig = lambda **kwargs: types.SimpleNamespace(**kwargs)
    module.SFTTrainer = _RecordingTrainer
    module.assert_canonical_dataset = lambda ds: None
    module.LoraConfig = lambda **kwargs: kwargs

    module.main()
    assert seen["tok_rev"] is None
    assert seen["model_rev"] is None
    assert seen["ds_rev"] == dataset_sha
