# Secret and scanner rules

The Hub scans every uploaded file. It flags things that look like credentials and blocks the
upload. The scan is blunt on purpose — a false positive costs one rename, a false negative
leaks a key.

## What trips it

- A variable whose name reads like a credential: `token`, `hf_token`, `api_key`, `secret`,
  `password`.
- A `token=` argument passed to a `huggingface_hub` call.
- A long opaque high-entropy string in a source file.
- A `.env` file, or a file that looks like one.

## The pattern that works

Put the credential in the environment and let the library find it:

```python
import os

# Kaggle: add an HF_TOKEN secret in Settings; Colab: userdata.get("HF_TOKEN")
os.environ["HF_TOKEN"] = secret_value

from huggingface_hub import whoami
print(whoami())
```

Never hold the secret in a variable whose name looks like a token, and never pass `token=`.
`huggingface_hub` reads the environment on its own; naming it explicitly is what trips the
scanner.

Do not read the secret into a variable at all when the library will do it:

```python
from huggingface_hub import login, whoami

login()          # interactive on a local machine
print(whoami())  # confirms the identity
```

## What never goes in an uploaded file

- The secret itself.
- A `.env` file, even a template with real-looking values.
- A Kaggle/Colab secret reference that resolves to a real value.
- A local token cache under `~/.cache/huggingface/`.

## In notebooks

A notebook cell that reads a secret must not print it. Write the value to the environment and
print only the account name:

```python
print(whoami().name)   # "Nanthasit"
```

Never `print(os.environ)`.

## When the scanner blocks a file

It is a false positive often enough that renaming is not always the answer. Do not split the
file, obfuscate it, or split the string to get past the check. Hand the file to the user for
upload through the web UI and say why.

If the file genuinely holds a secret, that is a different conversation: rotate the key first,
then upload the cleaned file.

## In the repo

`gitleaks` runs in CI and `.gitleaks.toml` holds the local policy. `.env` is gitignored —
copy `.env.example` instead. A key in a commit is a key to rotate, not a line to delete.

## After the push

- [publish-verify-loop.md](./publish-verify-loop.md) — the recipe
- [artifact-placement.md](./artifact-placement.md) — where the artifact belongs
