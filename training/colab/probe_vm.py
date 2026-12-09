"""Probe a fresh Colab VM before trusting it with a training run.

Answers the questions that decide whether `train_toolcalling_lora.py` can run
unmodified: is there a GPU, how much VRAM, which torch/CUDA, and are the
training libraries already importable at a usable version.

    colab run --gpu T4 training/colab/probe_vm.py

Run it first on any new accelerator: a Colab T4 has 16 GiB, so a 0.5B QLoRA
job fits with room to spare, but a `--high-mem` shape is wasted quota on a
model this small.
"""

import importlib
import shutil
import subprocess
import sys


def _report_gpu() -> None:
    if not shutil.which("nvidia-smi"):
        print("nvidia-smi: absent (no GPU attached)")
        return
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
        capture_output=True,
        text=True,
        check=False,
    )
    print("gpu:", out.stdout.strip() or out.stderr.strip())


def _report_versions() -> None:
    for name in ("torch", "transformers", "trl", "peft", "accelerate", "datasets", "bitsandbytes"):
        try:
            module = importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - a probe reports, it never raises
            print(f"{name}: IMPORT FAILED ({type(exc).__name__}: {exc})")
            continue
        print(f"{name}: {getattr(module, '__version__', 'unknown')}")


def _report_torch() -> None:
    try:
        import torch
    except Exception as exc:  # noqa: BLE001
        print("torch probe failed:", type(exc).__name__, exc)
        return

    print("cuda available:", torch.cuda.is_available())
    print("torch cuda:", torch.version.cuda)
    if torch.cuda.is_available():
        free, total = torch.cuda.mem_get_info()
        print(f"vram: {free / 2**30:.1f} GiB free / {total / 2**30:.1f} GiB total")
        print("device:", torch.cuda.get_device_name(0))
        print("bf16 supported:", torch.cuda.is_bf16_supported())


def main() -> None:
    print("python:", sys.version.split()[0], "|", sys.platform)
    print("uv:", shutil.which("uv") or "absent")
    _report_gpu()
    _report_versions()
    _report_torch()
    _, _, free = shutil.disk_usage("/")
    print(f"disk: {free / 2**30:.1f} GiB free")


if __name__ == "__main__":
    main()
