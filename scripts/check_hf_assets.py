#!/usr/bin/env python3
"""Check all Nanthasit HF assets - models, datasets, spaces."""
import argparse
import json
import os
import subprocess


def _hf_token() -> str:
    """Resolve the HF token lazily so `--help` works without a token file."""
    token = os.environ.get("HF_TOKEN", "").strip()
    if token:
        return token
    token_file = os.path.expanduser("~/.cache/huggingface/token")
    if os.path.exists(token_file):
        with open(token_file) as f:
            return f.read().strip()
    raise SystemExit(
        "No Hugging Face token found. Set HF_TOKEN or create ~/.cache/huggingface/token."
    )


def api(url):
    r = subprocess.run(
        ["curl", "-s", "-H", f"Authorization: Bearer {_hf_token()}", url],
        capture_output=True, text=True, timeout=15
    )
    return json.loads(r.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author", default="Nanthasit", help="HF username/org to list assets for.")
    parser.add_argument("--limit", type=int, default=50, help="Max items per asset type.")
    args = parser.parse_args()
    author, limit = args.author, args.limit

    # Models
    models = api(f"https://huggingface.co/api/models?author={author}&sort=downloads&direction=-1&limit={limit}")
    print("=== MODELS ===")
    print(f"Count: {len(models)}")
    for m in models:
        card = m.get('cardData') or {}
        tags = card.get('tags', [])
        print(f"  {m['id'].split('/')[1]:32s} | {m['downloads']:>6d} dl | {m.get('pipeline_tag','N/A'):20s} | likes:{m.get('likes',0)} | tags:{len(tags)}")

    # Datasets
    datasets = api(f"https://huggingface.co/api/datasets?author={author}&sort=downloads&direction=-1&limit={limit}")
    print("\n=== DATASETS ===")
    print(f"Count: {len(datasets)}")
    for d in datasets:
        print(f"  {d['id'].split('/')[1]:32s} | {d['downloads']:>6d} dl")

    # Spaces
    spaces = api(f"https://huggingface.co/api/spaces?author={author}&sort=downloads&direction=-1&limit={limit}")
    print("\n=== SPACES ===")
    print(f"Count: {len(spaces)}")
    for s in spaces:
        print(f"  {s['id'].split('/')[1]:32s} | likes:{s.get('likes',0)} | sdk:{s.get('sdk','N/A')}")


if __name__ == "__main__":
    main()
