import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_SCRIPT = Path(__file__).parents[1] / "scripts" / "skills_inventory.py"
_SPEC = spec_from_file_location("skills_inventory", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
Root = _MODULE.Root
scan = _MODULE.scan
build_report = _MODULE.build_report
main = _MODULE.main


def _skill(base: Path, dirname: str, body: str, name: str | None = None) -> Path:
    path = base / dirname / "SKILL.md"
    path.parent.mkdir(parents=True)
    header = f"name: {name}\n" if name else ""
    path.write_text(f"---\n{header}description: demo skill\n---\n\n{body}\n", encoding="utf-8")
    return path


def test_scan_uses_frontmatter_name_and_hashes_content(tmp_path: Path) -> None:
    _skill(tmp_path / "claude", "dir-name", "Body", name="real-name")

    (record,) = scan([Root(path=tmp_path / "claude", agent="claude", owner="sak")])

    assert record.name == "real-name"
    assert record.agent == "claude"
    assert record.owner == "sak"
    assert len(record.sha256) == 64


def test_scan_falls_back_to_directory_name_without_frontmatter_name(tmp_path: Path) -> None:
    _skill(tmp_path / "codex", "plain-skill", "Body")

    (record,) = scan([Root(path=tmp_path / "codex", agent="codex", owner="vendor:openai")])

    assert record.name == "plain-skill"


def test_report_flags_name_installed_in_two_agents_as_duplicate(tmp_path: Path) -> None:
    _skill(tmp_path / "a", "shared", "Same body")
    _skill(tmp_path / "b", "shared", "Same body")
    _skill(tmp_path / "a", "only-a", "Other")

    report = build_report(
        scan([Root(tmp_path / "a", "claude", "sak"), Root(tmp_path / "b", "codex", "sak")])
    )

    assert report["duplicates"] == {"shared": ["claude", "codex"]}
    assert report["drift"] == {}
    assert report["totals"] == {"files": 3, "unique_names": 2, "unique_content": 2}


def test_report_flags_same_name_with_different_content_as_drift(tmp_path: Path) -> None:
    _skill(tmp_path / "a", "memory", "Version one")
    _skill(tmp_path / "b", "memory", "Version two")

    report = build_report(
        scan([Root(tmp_path / "a", "sakthai", "sak"), Root(tmp_path / "b", "saksee", "sak")])
    )

    assert list(report["drift"]) == ["memory"]
    assert len(report["drift"]["memory"]) == 2


def test_scan_skips_package_caches_and_marketplace_catalogs(tmp_path: Path) -> None:
    root = tmp_path / "home"
    _skill(root / "kept", "real", "Body")
    _skill(root / ".cache" / "uv" / "pkg", "cached", "Body")
    _skill(root / "plugins" / "marketplaces" / "catalog", "listed", "Body")
    _skill(root / "node_modules" / "lib", "vendored", "Body")

    names = [r.name for r in scan([Root(root, "claude", "sak")])]

    assert names == ["real"]


def test_main_writes_manifest_json(tmp_path: Path) -> None:
    _skill(tmp_path / "skills", "alpha", "Body")
    out = tmp_path / "manifest.json"

    code = main(["--root", f"claude:sak:{tmp_path / 'skills'}", "--out", str(out)])

    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["totals"]["files"] == 1
    assert data["skills"][0]["name"] == "alpha"
    assert data["skills"][0]["agent"] == "claude"
