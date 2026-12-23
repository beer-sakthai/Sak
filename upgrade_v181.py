#!/usr/bin/env python3
"""Upgrade cycle-suite to v1.8.1: replace the 660 rows of `irrelevance_near_miss` with repaired ones.

Input: the renamed rows in Nanthasit/sakthai-cycle-suite-v171/parts (same ids, same order as the live track).
Three more repairs are applied on top, all rule-based:
  1. wrong sums (Celsius to Fahrenheit, derivatives) are recalculated;
  2. a tool that really can do the request is taken out of the row, so answering in text or declining is correct;
  3. equations with two roots list both roots in the final answer.
Nothing is appended: the track keeps 600 train and 60 validation rows. The result is proposed as a pull request.
"""
import hashlib, json, math, re, sys

SRC, DST, TRACK = "Nanthasit/sakthai-cycle-suite-v171", "Nanthasit/sakthai-cycle-suite-v1", "irrelevance_near_miss"
SHA = {"train": "238ab052a08e253108913f253ab0f090eec5c255c0a05a675478253413a86e67",
       "validation": "ec1b13efca576b6e9fede1beb19828e7a0dc8e3a6fc2145926bd29d338f8fbdc"}
PARTS, ROWS = {"train": 18, "validation": 2}, {"train": 600, "validation": 60}
CAN_DO = [("BMI", {"body_index_from_metrics", "weight_height_ratio"}), ("definite integral", {"area_under_curve"}),
          ("Compute the derivative", {"calculus.compute_derivative"}), ("order a pepperoni", {"order_food"}),
          ("hotel room", {"reserve_lodging"}), ("jazz music", {"play_music"}), ("Instagram", {"social_media_post"}),
          ("table at Luigi", {"restaurant_reservation"}), ("video call", {"video_call"}), ("living room lights", {"smart_home"})]
SPARE = ["clock_in_zone", "condense_passage"]


def show(x):
    return str(int(round(x))) if abs(x - round(x)) < 1e-9 else f"{x:.4f}".rstrip("0").rstrip(".")


def tool_names(row):
    return [t["function"]["name"] for t in row["tools"]]


def repair(row, pool, count):
    row = json.loads(json.dumps(row))
    q, reply = row["messages"][1]["content"], row["messages"][2]
    a, head = reply["content"], None
    m = re.match(r"Convert (-?\d+)°C to Fahrenheit\.$", q)
    if m:
        f = round(int(m[1]) * 9 / 5 + 32, 2)
        new = a.split("F = C")[0] + f"F = C × 9/5 + 32 = {f}°F.\nFinal answer: {f}°F."
        count["temperature"] += new != a; a = new
    m = re.match(r"Compute the derivative of (-?\d*)x(?:\^(\d+))?(?:\+\d+)? at x = (-?\d+)\.$", q)
    if m:
        c, k, x = int(m[1] or 1), int(m[2] or 1), int(m[3])
        v = c * k * x ** (k - 1)
        new = re.sub(r"the value is -?[\d.]+\.\nFinal answer:.*$", f"the value is {v}.\nFinal answer: {v}.", a, flags=re.S)
        assert new.endswith(f"Final answer: {v}."), q
        count["derivative"] += new != a; a = new
    m = re.match(r"Solve (-?\d+)x² \+ \((-?\d+)\)x \+ \((-?\d+)\) = 0\.$", q)
    if m:
        p, b, c = map(int, m.groups()); d = b * b - 4 * p * c
        r = re.search(r"Roots: (x = -?[\d.]+?), (x = -?[\d.]+?)\.\n", a)
        if d > 0 and r:
            new = a.split("Final answer:")[0] + f"Final answer: {r[1]} or {r[2]}."
            count["both_roots"] += new != a; a = new
    able = set().union(*(t for key, t in CAN_DO if key in q)) & set(tool_names(row))
    if able:
        count["matching_tool_removed"] += 1
        row["tools"] = [t for t in row["tools"] if t["function"]["name"] not in able]
        for s in SPARE:
            if len(row["tools"]) < 2 and s not in tool_names(row):
                row["tools"].append(json.loads(json.dumps(pool[s])))
        a = re.sub(r"\(available: [^)]*\)", "(available: " + ", ".join(tool_names(row)) + ")", a)
    if a != reply["content"] or able:
        row["source"] += "+v181-fixed"
    reply["content"] = a
    return row


def verify(new, old):
    seen = {}
    for s in new:
        assert len(new[s]) == ROWS[s] and [r["id"] for r in new[s]] == [r["id"] for r in old[s]], s
        for n, o in zip(new[s], old[s]):
            q, a, t = n["messages"][1]["content"], n["messages"][2]["content"], tool_names(n)
            assert q == o["messages"][1]["content"] and n["messages"][0] == o["messages"][0]
            assert not any(m.get("tool_calls") for m in n["messages"])
            assert len(t) >= 2 and len(set(t)) == len(t), n["id"]
            assert not set().union(*(x for key, x in CAN_DO if key in q)) & set(t), n["id"]
            m = re.search(r"\(available: ([^)]*)\)", a)
            assert not m or m[1].split(", ") == t, n["id"]
            assert q not in seen, q
            seen[q] = 1


def edit(text, pairs):
    for a, b in pairs:
        assert text.count(a) == 1, ("README text not found once", a[:60], text.count(a))
        text = text.replace(a, b)
    return text


def main():
    from huggingface_hub import CommitOperationAdd, HfApi, hf_hub_download
    api = HfApi()
    read = lambda repo, f: open(hf_hub_download(repo, f, repo_type="dataset"), "rb").read()
    old, new, count = {}, {}, dict.fromkeys(["temperature", "derivative", "both_roots", "matching_tool_removed"], 0)
    for s in PARTS:
        b = b"".join(read(SRC, f"parts/{s}-{i:03d}.jsonl") for i in range(PARTS[s]))
        assert hashlib.sha256(b).hexdigest() == SHA[s], f"{s}: source rows changed"
        old[s] = [json.loads(l) for l in b.decode("utf-8").split("\n") if l]
        live = [json.loads(l)["id"] for l in read(DST, f"data/{TRACK}/{s}.jsonl").decode("utf-8").split("\n") if l]
        assert live == [r["id"] for r in old[s]], f"{s}: live rows are not the ones expected, stopping"
    pool = {t["function"]["name"]: t for s in old for r in old[s] for t in r["tools"]}
    for s in old:
        new[s] = [repair(r, pool, count) for r in old[s]]
    verify(new, old)
    out = {s: "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new[s]).encode("utf-8") for s in new}
    print("fixed:", count)

    card = read(DST, "README.md").decode("utf-8")
    w = re.search(r"> \*\*Benchmark overlap in the `irrelevance_near_miss` track.*?exclude this track\.\n", card, re.S)
    assert w, "warning not found in README"
    note = (f"> **Version note (`v1.8.1`):** Replaces all 660 rows of `irrelevance_near_miss` (same ids and row counts, nothing appended). Benchmark-named tools have new names, near-copies of BFCL questions are reworded, "
            f"{count['temperature'] + count['derivative']} wrong or unclear maths answers are corrected, {count['both_roots']} equations now give both roots, and {count['matching_tool_removed']} rows no longer offer a tool that could have done the request. "
            "Generated by [`scripts/upgrade_v181.py`](scripts/upgrade_v181.py). The other 7 tracks are unchanged.\n\n")
    card = edit(card, [
        (w[0], "> **Fixed in v1.8.1: the `irrelevance_near_miss` track.** In v1.6.0 to v1.8.0 most of its tool names were BFCL v3 function names, and 92 questions shared 8-word runs with BFCL prompts. "
               "Models trained on those versions can score higher on BFCL irrelevance than their real abstention ability, so keep that caveat on their scores.\n"),
        ("> **Version note (`v1.8.0`):**", note + "> **Version note (`v1.8.0`):**")])
    rep = json.loads(read(DST, "build_report.json"))
    rep["version"] = "1.8.1"
    rep["versions"]["1.8.1"] = {"replaced_track": TRACK, "train_rows": 600, "validation_rows": 60, "generator": "scripts/upgrade_v181.py", "source": SRC, "fixes": count}
    files = {f"data/{TRACK}/{s}.jsonl": out[s] for s in out}
    files |= {"README.md": card.encode("utf-8"), "build_report.json": (json.dumps(rep, indent=2, ensure_ascii=False) + "\n").encode("utf-8")}
    try:
        files["scripts/upgrade_v181.py"] = open(__file__, "rb").read()
    except NameError:
        pass
    if "--dry-run" in sys.argv:
        return files
    pr = api.create_commit(repo_id=DST, repo_type="dataset", create_pr=True, commit_message="v1.8.1: replace irrelevance_near_miss with repaired rows",
                           commit_description="Replaces 660 rows, appends none. Please review before merging.",
                           operations=[CommitOperationAdd(path_in_repo=p, path_or_fileobj=b) for p, b in files.items()])
    print("Pull request opened (nothing is merged):", pr.pr_url)


if __name__ == "__main__":
    main()
