# Publish-verify loop

The complete recipe for putting an artifact on the Hub and proving it arrived.

## Why verify at all

A Hub push reports success for things that did not land: a stale commit, a file ignored by
`.gitattributes`, a path that does not exist in the repo, a partial multi-file commit. The
only proof is a re-download that matches the source byte for byte.

Check the file list after the push too. A directory upload can silently skip files whose
extension `.gitattributes` excludes.

## One file

```bash
hf upload Nanthasit/hub-maintenance logs/2026-07-04-eval-pack.json logs/2026-07-04-eval-pack.json
hf download Nanthasit/hub-maintenance logs/2026-07-04-eval-pack.json --local-dir /tmp/verify
diff <(sha256sum logs/2026-07-04-eval-pack.json | cut -d' ' -f1) \
     <(sha256sum /tmp/verify/logs/2026-07-04-eval-pack.json | cut -d' ' -f1)
```

Empty output from `diff` means the hashes match.

## A whole directory

```bash
hf upload Nanthasit/sakthai-bench-v2 eval_packs/0.5b-adapters/ eval_packs/0.5b-adapters/
```

The trailing slash on the source path uploads the folder's *contents* under the target
prefix. Without it, the local folder name is appended and the artifact lands one level
deeper than intended.

Then list the remote tree and compare it to the local one:

```bash
hf repo-files Nanthasit/sakthai-bench-v2 --path-in-repo eval_packs/0.5b-adapters
```

## The API, for private repos and for scripted work

```python
from huggingface_hub import HfApi, hf_hub_download
import hashlib

api = HfApi()
repo = "Nanthasit/hub-maintenance"
api.upload_file(
    path_or_fileobj="logs/2026-07-04-eval-pack.json",
    path_in_repo="logs/2026-07-04-eval-pack.json",
    repo_id=repo,
    repo_type="dataset",
    commit_message="add: eval-pack maintenance log",
)

local = open("logs/2026-07-04-eval-pack.json", "rb").read()
remote = open(hf_hub_download(repo, "logs/2026-07-04-eval-pack.json", repo_type="dataset"), "rb").read()
assert local == remote, hashlib.sha256(local).hexdigest()
```

Private repos have no viewer on a free account. That is expected, not an error — verify by
download, not by opening a URL.

## One commit, many files

Prefer a single commit over many. It keeps the history readable and the verification simple
because there is one sha to check.

```python
from huggingface_hub import CommitOperationAdd, HfApi

api = HfApi()
operations = [
    CommitOperationAdd(path_in_repo=f"eval_packs/{name}/file", path_or_fileobj=f"pack/{name}/file")
    for name in files
]
api.create_commit(
    "Nanthasit/sakthai-bench-v2",
    repo_type="dataset",
    operations=operations,
    commit_message="add: eval pack for the 0.5B adapters",
)
```

## When the upload is blocked

The scanner rejects files that look like they carry credentials: a variable named like a
token, a `token=` argument, a long opaque string in a source file. It is a false positive
often enough that renaming is not always the answer.

Do not split the file or obfuscate it to get past the check. Hand the file to the user for
upload through the web UI and say why.

## After the push

- [artifact-placement.md](./artifact-placement.md) — where the artifact belongs
- [secret-and-scanner-rules.md](./secret-and-scanner-rules.md) — what trips the scanner
