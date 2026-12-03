#!/usr/bin/env python3
"""Inspect and prune GitHub code-scanning analyses by the tool that produced them.

Why this exists
---------------
A code-scanning alert is only ever closed by a *newer analysis from the same
tool* that no longer reports it. When a scanning workflow is deleted, the
alerts it uploaded lose their producer: nothing will ever re-analyse that ref
under that tool name, so those alerts stay open on the Security tab forever.
No commit, no PR, and no other scanner can clear them — the only supported
remedy is to delete the orphaned analyses (or dismiss the alerts one by one).

``list`` is the everyday use: it is the only way to see what is actually on the
Security tab without clicking through the web UI, and it groups alerts by the
tool that reported them so a dormant tool is obvious at a glance. ``delete`` is
for the orphan case above, and no tool on this repository currently needs it —
see ``docs/code-scanning-sweep-2026-08-12.md``. ``dismiss`` records an alert
that no commit can close as accepted risk (``docs/scorecard-accepted-risks.md``).

Usage
-----
``list`` needs a token with **read** access to code-scanning alerts; ``delete``
and ``dismiss`` need **write**. The fine-grained repository permission is
"Code scanning alerts"; a classic PAT needs ``security_events`` (or ``repo``
for a private repository). A workflow can grant its own ``GITHUB_TOKEN`` the
same permission per job — see ``.github/workflows/code-scanning-cleanup.yml``,
which is how this runs without a PAT.

    export GITHUB_TOKEN=...            # an Actions checkout token will not do

    # What is on the dashboard, grouped by the tool that reported it
    python scripts/code_scanning_analyses.py list

    # ... plus every open alert, with its rule, ref and location
    python scripts/code_scanning_analyses.py list --alerts

    # Everything a given tool ever uploaded, oldest first
    python scripts/code_scanning_analyses.py list --tool Scorecard --analyses

    # Why an alert left the open list: dismissed as accepted risk, or fixed?
    python scripts/code_scanning_analyses.py list --alerts --state dismissed

    # Dry run: show exactly which analyses would be deleted
    python scripts/code_scanning_analyses.py delete --tool SomeDeadTool

    # Actually delete them
    python scripts/code_scanning_analyses.py delete --tool SomeDeadTool --apply

    # Dismiss one alert as won't fix (drop --apply for a dry run)
    python scripts/code_scanning_analyses.py dismiss --alert 123 --comment "why" --apply

Deleting analyses is irreversible and removes the alerts derived from them.
``delete`` is a dry run unless ``--apply`` is passed, and it refuses to touch a
tool whose name it did not find on the dashboard. ``dismiss`` is a dry run too,
and only acts on an open alert; a dismissed alert can be reopened on the
Security tab.

Only the standard library is used, so this runs without installing the project.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from typing import Any

API_ROOT = "https://api.github.com"
DEFAULT_REPO = "beer-sakthai/Sak"
PER_PAGE = 100
# GitHub caps code-scanning pagination well below this; the guard only exists so
# a paging bug can't spin forever against the live API.
MAX_PAGES = 200


# How `list --tool` shows an analysis uploaded without a category, and what
# `delete --category` accepts to select exactly those.
NO_CATEGORY = "(none)"

# What the alerts API accepts for `dismissed_reason`, and its length limit for
# `dismissed_comment`; a longer comment is rejected with a 422.
DISMISS_REASONS = ("false positive", "won't fix", "used in tests")
DISMISS_COMMENT_LIMIT = 280


class ApiError(RuntimeError):
    """An API call failed in a way the caller should see verbatim."""


class PageLimitError(ApiError):
    """A list endpoint has more than ``MAX_PAGES`` pages."""


def _get_next_url(link_header: str | None) -> str | None:
    """Extract the next URL from a Link header."""
    if not link_header:
        return None
    for link in link_header.split(","):
        parts = link.split(";")
        if len(parts) >= 2:
            url_part = parts[0].strip()
            rel_part = parts[1].strip()
            if url_part.startswith("<") and url_part.endswith(">") and rel_part == 'rel="next"':
                return url_part[1:-1]
    return None


def _request(
    method: str,
    path: str,
    token: str,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any, str | None]:
    """Perform one API call. Returns ``(status, parsed_body_or_None, next_url)``."""
    if path.startswith("http://") or path.startswith("https://"):
        url = path
    else:
        url = f"{API_ROOT}{path}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        # nosec B310 — fixed https://api.github.com host assembled from module
        # constants; the scheme is never caller-supplied. The file already
        # carried the ruff equivalent (`noqa: S310`) but not the bandit one.
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 # nosec B310
            raw = resp.read().decode("utf-8")
            next_url = _get_next_url(resp.headers.get("Link"))
            return resp.status, (json.loads(raw) if raw.strip() else None), next_url
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw) if raw.strip() else None
        except json.JSONDecodeError:
            body = {"message": raw}
        return exc.code, body, None


def _paginate(path: str, token: str, params: dict[str, Any]) -> list[Any]:
    """Collect every page of a list endpoint."""
    out: list[Any] = []
    current_path = path
    current_params: dict[str, Any] | None = {**params, "per_page": PER_PAGE}
    for _ in range(MAX_PAGES):
        status, body, next_url = _request("GET", current_path, token, current_params)
        if status == 403:
            raise ApiError(
                f"403 from {path}: {_message(body)}\n"
                "The token lacks the code-scanning permission. A repository "
                "Actions token cannot read this endpoint — use a PAT with the "
                '"Code scanning alerts" permission (classic: security_events).'
            )
        if status == 404:
            # No analyses/alerts at all, or the feature is off for this repo.
            return out
        if status >= 400:
            raise ApiError(f"{status} from {current_path}: {_message(body)}")
        if not isinstance(body, list) or not body:
            return out
        out.extend(body)
        if not next_url:
            return out
        current_path = next_url
        current_params = None
    raise PageLimitError(f"Refusing to page past {MAX_PAGES} pages of {path}")


def _message(body: Any) -> str:
    if isinstance(body, dict):
        return str(body.get("message", body))
    return str(body)


def _tool_name(entry: dict[str, Any]) -> str:
    """The tool name an analysis or alert was reported under."""
    tool = entry.get("tool") or {}
    return str(tool.get("name") or "(unknown)")


def fetch_alerts(repo: str, token: str, state: str = "open") -> list[dict[str, Any]]:
    """Alerts in one state, or every state when ``state`` is ``all``.

    The API filters by a single state, and omitting the parameter returns every
    state rather than just the open ones. ``all`` therefore means "send no
    filter" — which is the whole point of this flag: an alert that stops
    appearing under ``open`` has either been fixed or dismissed, and only a
    read that includes the other states can tell those apart.
    """
    params = {} if state == "all" else {"state": state}
    return _paginate(f"/repos/{repo}/code-scanning/alerts", token, params)


def fetch_analyses(repo: str, token: str, tool: str | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {}
    if tool:
        params["tool_name"] = tool
    return _paginate(f"/repos/{repo}/code-scanning/analyses", token, params)


def group_by_tool(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        grouped[_tool_name(entry)].append(entry)
    return dict(grouped)


def _print_table(rows: list[tuple[str, ...]], headers: tuple[str, ...]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    print(line)
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))


def _alert_state(alert: dict[str, Any]) -> str:
    """An alert's state, with the dismissal reason folded in when there is one.

    A dismissed alert leaves the ``open`` listing looking exactly like a fixed
    one, so the reason is the part worth printing.
    """
    state = str(alert.get("state") or "?")
    reason = alert.get("dismissed_reason")
    if reason:
        return f"{state} ({reason})"
    return state


def cmd_list(args: argparse.Namespace, token: str) -> int:
    state = getattr(args, "state", "open")
    alerts = fetch_alerts(args.repo, token, state)
    try:
        analyses = fetch_analyses(args.repo, token, args.tool)
    except PageLimitError:
        if args.tool:
            raise
        # Every tool's whole upload history no longer fits under MAX_PAGES. The
        # alerts are still worth reporting; one tool's analyses stay reachable
        # through --tool, which the API filters server-side.
        print(
            f"Analysis history exceeds {MAX_PAGES} pages; the analyses column is "
            "omitted. Pass --tool to list one tool's analyses.",
            file=sys.stderr,
        )
        analyses = []

    by_tool_alerts = group_by_tool(alerts)
    by_tool_analyses = group_by_tool(analyses)

    label = "Open" if state == "open" else state.capitalize()
    print(f"{label} code-scanning alerts on {args.repo}: {len(alerts)}")
    print()

    rows: list[tuple[str, ...]] = []
    for tool in sorted(set(by_tool_alerts) | set(by_tool_analyses)):
        tool_analyses = by_tool_analyses.get(tool, [])
        latest = max((a.get("created_at", "") for a in tool_analyses), default="-")
        rows.append(
            (
                tool,
                str(len(by_tool_alerts.get(tool, []))),
                str(len(tool_analyses)),
                latest or "-",
            )
        )
    if rows:
        count_header = "open alerts" if state == "open" else f"{state} alerts"
        _print_table(rows, ("tool", count_header, "analyses", "latest analysis"))
    else:
        print("Nothing reported.")

    if args.tool and analyses:
        # A tool can upload under several categories (one per workflow/job or
        # explicit `category:`), and GitHub tracks each as its own
        # configuration. One that stops uploading is reported as a warning on
        # the tool-status page even when the live category is clean, so show
        # them apart: a stale category is the one whose latest analysis stopped.
        print()
        print(f"--- {args.tool} by category ---")
        by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for a in analyses:
            by_category[str(a.get("category") or "")].append(a)
        _print_table(
            [
                (
                    cat or NO_CATEGORY,
                    str(len(items)),
                    max((a.get("created_at", "") for a in items), default="-") or "-",
                )
                for cat, items in sorted(by_category.items())
            ],
            ("category", "analyses", "latest analysis"),
        )

    if args.alerts:
        print()
        for tool in sorted(by_tool_alerts):
            print(f"--- {tool}: {state} alerts ---")
            for a in sorted(
                by_tool_alerts[tool], key=lambda x: str((x.get("rule") or {}).get("id", ""))
            ):
                rule = a.get("rule") or {}
                inst = a.get("most_recent_instance") or {}
                loc = inst.get("location") or {}
                sev = rule.get("security_severity_level") or rule.get("severity")
                print(
                    f"  #{a.get('number')}  {rule.get('id')}  sev={sev}  "
                    f"state={_alert_state(a)}  "
                    f"ref={inst.get('ref')}  "
                    f"{loc.get('path') or '-'}:{loc.get('start_line') or '-'}"
                )
                msg = (inst.get("message") or {}).get("text") or ""
                if msg:
                    print(f"      {msg.splitlines()[0][:160]}")

    if args.analyses:
        print()
        for tool in sorted(by_tool_analyses):
            print(f"--- {tool} ---")
            for a in sorted(by_tool_analyses[tool], key=lambda x: x.get("created_at", "")):
                print(
                    f"  id={a.get('id')}  {a.get('created_at')}  ref={a.get('ref')}  "
                    f"category={a.get('category')}  results={a.get('results_count')}  "
                    f"deletable={a.get('deletable')}"
                )
    return 0


def cmd_delete(args: argparse.Namespace, token: str) -> int:
    analyses = fetch_analyses(args.repo, token, args.tool)
    category = getattr(args, "category", None)
    if category == NO_CATEGORY:
        # `list --tool` prints an uncategorized analysis as NO_CATEGORY; a
        # blank input can't select it, because blank means "every category".
        category = ""
    if category is not None:
        # Retire one stale configuration without touching a live one that
        # uploads under the same tool name.
        analyses = [a for a in analyses if str(a.get("category") or "") == category]
    if not analyses:
        scope = f"tool {args.tool!r}" + (f" category {category!r}" if category is not None else "")
        print(
            f"No analyses found for {scope} on {args.repo}. "
            "Run `list --tool` to see the exact names as GitHub spells them.",
            file=sys.stderr,
        )
        return 1

    # Newest first: deleting in this order keeps every remaining analysis a
    # valid "latest" for its ref, which is what the API's own delete chain does.
    ordered = sorted(analyses, key=lambda a: int(a.get("id", 0)), reverse=True)
    total_results = sum(int(a.get("results_count") or 0) for a in ordered)

    print(f"Tool:     {args.tool}")
    if category is not None:
        print(f"Category: {category or NO_CATEGORY}")
    print(f"Repo:     {args.repo}")
    print(f"Analyses: {len(ordered)}  (reporting {total_results} results in total)")
    print()
    for a in ordered:
        print(
            f"  id={a.get('id')}  {a.get('created_at')}  ref={a.get('ref')}  "
            f"results={a.get('results_count')}"
        )
    print()

    if not args.apply:
        print("Dry run. Re-run with --apply to delete these analyses.")
        print("Deleting an analysis also removes the alerts derived from it, permanently.")
        return 0

    deleted = 0
    for a in ordered:
        analysis_id = a.get("id")
        status, body, _ = _request(
            "DELETE",
            f"/repos/{args.repo}/code-scanning/analyses/{analysis_id}",
            token,
            {"confirm_delete": "true"},
        )
        if status == 404:
            # Already gone — deleting one analysis can cascade to others.
            print(f"  id={analysis_id}: already deleted")
            continue
        if status >= 400:
            print(f"  id={analysis_id}: {status} {_message(body)}", file=sys.stderr)
            return 1
        deleted += 1
        print(f"  id={analysis_id}: deleted")

    print()
    print(f"Deleted {deleted} analysis/analyses for {args.tool}.")
    print("Re-run `list` to confirm the tool no longer appears.")
    return 0


def cmd_dismiss(args: argparse.Namespace, token: str) -> int:
    comment = args.comment.strip()
    if not comment:
        print("A dismissal needs a comment saying why.", file=sys.stderr)
        return 1
    if len(comment) > DISMISS_COMMENT_LIMIT:
        print(
            f"The comment is {len(comment)} characters; GitHub accepts at most "
            f"{DISMISS_COMMENT_LIMIT}.",
            file=sys.stderr,
        )
        return 1

    path = f"/repos/{args.repo}/code-scanning/alerts/{args.alert}"
    status, alert, _ = _request("GET", path, token)
    if status >= 400:
        print(f"#{args.alert}: {status} {_message(alert)}", file=sys.stderr)
        return 1
    rule = (alert.get("rule") or {}).get("id", "?")
    state = alert.get("state")
    print(f"Alert #{args.alert}: {_tool_name(alert)} {rule}, state={state}")
    if state == "dismissed":
        print("Already dismissed; nothing to do.")
        return 0
    if state != "open":
        print(f"Only an open alert can be dismissed, and this one is {state}.", file=sys.stderr)
        return 1

    print(f"Reason:  {args.reason}")
    print(f"Comment: {comment}")
    if not args.apply:
        print("Dry run. Re-run with --apply to dismiss it.")
        return 0

    payload = {"state": "dismissed", "dismissed_reason": args.reason, "dismissed_comment": comment}
    status, alert, _ = _request("PATCH", path, token, body=payload)
    if status >= 400:
        print(f"#{args.alert}: {status} {_message(alert)}", file=sys.stderr)
        return 1
    print(f"Alert #{args.alert} is now {alert.get('state')}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="code_scanning_analyses.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO),
        help=f"owner/name (default: {DEFAULT_REPO}, or $GITHUB_REPOSITORY)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="show alerts and analyses grouped by tool")
    p_list.add_argument("--tool", help="restrict the analyses column to one tool")
    p_list.add_argument(
        "--state",
        choices=("open", "closed", "dismissed", "fixed", "all"),
        default="open",
        help=(
            "which alert state to list (default: open). Use `dismissed` or `all` "
            "to tell an alert that was accepted as risk apart from one a fix closed"
        ),
    )
    p_list.add_argument(
        "--alerts",
        action="store_true",
        help="also print every open alert, with its rule, ref and location",
    )
    p_list.add_argument(
        "--analyses",
        action="store_true",
        help="also print every individual analysis",
    )
    p_list.set_defaults(func=cmd_list)

    p_del = sub.add_parser("delete", help="delete every analysis uploaded by one tool")
    p_del.add_argument("--tool", required=True, help="tool name exactly as `list` prints it")
    p_del.add_argument(
        "--category",
        help=(
            "only delete this category's analyses, exactly as `list --tool` prints it "
            f"(`{NO_CATEGORY}` selects analyses uploaded without a category)"
        ),
    )
    p_del.add_argument(
        "--apply",
        action="store_true",
        help="perform the deletion (without this the command only reports)",
    )
    p_del.set_defaults(func=cmd_delete)

    p_dis = sub.add_parser("dismiss", help="dismiss one open alert as accepted risk")
    p_dis.add_argument("--alert", type=int, required=True, help="alert number, as `list --alerts` prints it")
    p_dis.add_argument(
        "--comment",
        required=True,
        help=f"why it is dismissed (at most {DISMISS_COMMENT_LIMIT} characters)",
    )
    p_dis.add_argument(
        "--reason", choices=DISMISS_REASONS, default="won't fix", help="default: won't fix"
    )
    p_dis.add_argument(
        "--apply",
        action="store_true",
        help="perform the dismissal (without this the command only reports)",
    )
    p_dis.set_defaults(func=cmd_dismiss)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not token:
        print("Set GITHUB_TOKEN (or GH_TOKEN) first.", file=sys.stderr)
        return 2

    try:
        return int(args.func(args, token))
    except ApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
