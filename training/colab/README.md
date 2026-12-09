# Training on Google Colab

HF Jobs returns `402 Payment Required` for this account, so the v4 run uses
Colab's GPU VMs instead. Same training script, same env contract — only the
launcher changes.

## Install (once)

```bash
uv tool install --with keyrings.alt google-colab-cli   # the `colab` binary
uv tool install "git+https://github.com/googlecolab/colab-mcp"  # optional, notebook work only
```

Two notes, both learned the hard way:

- Install the CLI from `google-colab-cli`, **not** the PyPI package named
  `colab-mcp`. That name is an unrelated project; the real MCP server is
  `googlecolab/colab-mcp` on GitHub.
- `keyrings.alt` is required on boxes without an OS keyring. Without it the CLI
  prints `Could not read the OAuth token from the OS keyring` and re-runs OAuth
  on every command.

The MCP server is only useful for in-notebook editing: it exposes one tool,
`open_colab_browser_connection`, which needs a browser tab. Headless training
goes through the CLI.

## Authenticate

```bash
colab sessions      # prints an OAuth URL on first use; paste the code back
colab usage         # compute-unit balance
```

The OAuth flow is PKCE: the URL and the code must come from the *same*
invocation. If a code is rejected with `Invalid code verifier`, the process that
printed the URL was already dead — start a new one.

## Probe the VM first

```bash
colab run --gpu T4 training/colab/probe_vm.py
```

## Train v4

```bash
colab run --gpu T4 --timeout 0 \
  --env DATASET_ID=Nanthasit/sakthai-combined-v13 \
  --env BASE_MODEL=Qwen/Qwen2.5-0.5B-Instruct \
  --env OUTPUT_REPO=Nanthasit/sakthai-context-0.5b-lora-v4 \
  --env REQUIRE_CANONICAL_DATASET=1 \
  --env HF_TOKEN="$HF_TOKEN" \
  training/hf-jobs/train_toolcalling_lora.py
```

`--timeout 0` disables the 30-second no-output watchdog, which would otherwise
kill a run during a long epoch. `REQUIRE_CANONICAL_DATASET=1` keeps the guard
from PR #77: the job refuses a dataset that teaches a wire format the runtime
never sends.

The adapter is pushed to `OUTPUT_REPO` by the script itself. Merge it on the
same VM (`train/../hf-jobs/merge_lora.py`) rather than locally — this repo's dev
box has ~1.7 GiB RAM, and a bf16 merge of even a 0.5B model does not fit.
