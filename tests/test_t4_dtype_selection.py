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
    for name in ("SAK_DTYPE", "PUSH_TO_HUB", "OUTPUT_DIR"):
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
