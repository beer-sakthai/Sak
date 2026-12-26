"""Tests for session checkpoint stores (file-backed and Firestore-backed)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from sakthai.memory.session_store import FileSessionStore, FirestoreSessionStore
from sakthai.memory.store import MemoryStore


def _values(store: MemoryStore) -> list[str]:
    return sorted(f.value for f in store.list_facts())


def test_file_store_round_trip_reverts_memory(tmp_path: Path) -> None:
    store = MemoryStore(":memory:")
    store.add_fact("before", kind="note")
    sessions = FileSessionStore(tmp_path / "cp")

    sid = sessions.create_checkpoint(
        "snap-1", memory_store=store, session_data={"turn": 3}, metadata={"by": "test"}
    )
    assert sid == "snap-1"
    snap = sessions.get_checkpoint("snap-1")
    assert snap is not None
    assert snap.session_data == {"turn": 3}
    assert snap.metadata == {"by": "test"}

    store.add_fact("after", kind="note")
    assert sessions.revert_checkpoint("snap-1", memory_store=store) is True
    assert _values(store) == ["before"]


def test_file_store_defaults_to_sakthai_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sakthai.memory.session_store.sakthai_home", lambda: tmp_path)
    sessions = FileSessionStore()
    assert sessions.checkpoints_dir == tmp_path / "checkpoints"
    assert sessions.checkpoints_dir.is_dir()


def test_file_store_sanitizes_snapshot_id(tmp_path: Path) -> None:
    sessions = FileSessionStore(tmp_path)
    sessions.create_checkpoint("../escape/id")
    assert list(tmp_path.glob("*.json")) == [tmp_path / "___escape_id.json"]
    assert sessions.list_checkpoints() == ["___escape_id"]


def test_file_store_missing_and_corrupt_checkpoints(tmp_path: Path) -> None:
    sessions = FileSessionStore(tmp_path)
    assert sessions.get_checkpoint("nope") is None
    assert sessions.revert_checkpoint("nope") is False

    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert sessions.get_checkpoint("bad") is None


def test_file_store_revert_without_memory_snapshot_is_noop(tmp_path: Path) -> None:
    sessions = FileSessionStore(tmp_path)
    sessions.create_checkpoint("empty")
    store = MemoryStore(":memory:")
    store.add_fact("kept", kind="note")
    assert sessions.revert_checkpoint("empty", memory_store=store) is True
    assert _values(store) == ["kept"]


class _Doc:
    def __init__(self, doc_id: str, data: dict[str, Any] | None) -> None:
        self.id = doc_id
        self._data = data
        self.exists = data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return self._data


class _DocRef:
    def __init__(self, docs: dict[str, dict[str, Any]], doc_id: str) -> None:
        self._docs = docs
        self._id = doc_id

    def set(self, data: dict[str, Any]) -> None:
        self._docs[self._id] = data

    def get(self) -> _Doc:
        return _Doc(self._id, self._docs.get(self._id))


class _Collection:
    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}

    def document(self, doc_id: str) -> _DocRef:
        return _DocRef(self.docs, doc_id)

    def stream(self) -> list[_Doc]:
        return [_Doc(k, v) for k, v in self.docs.items()]


class _Client:
    def __init__(self) -> None:
        self.collections: dict[str, _Collection] = {}

    def collection(self, name: str) -> _Collection:
        return self.collections.setdefault(name, _Collection())


def test_firestore_store_with_client_round_trip() -> None:
    client = _Client()
    sessions = FirestoreSessionStore(collection_name="cps", client=client)
    store = MemoryStore(":memory:")
    store.add_fact("before", kind="note")

    sessions.create_checkpoint("s1", memory_store=store, session_data={"a": 1})
    assert "s1" in client.collections["cps"].docs
    assert sessions.list_checkpoints() == ["s1"]
    assert sessions.get_checkpoint("missing") is None

    store.add_fact("after", kind="note")
    assert sessions.revert_checkpoint("s1", memory_store=store) is True
    assert _values(store) == ["before"]
    assert sessions.revert_checkpoint("missing") is False


def test_firestore_store_falls_back_to_memory_without_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "google.cloud", None)
    sessions = FirestoreSessionStore()

    sessions.create_checkpoint("local", session_data={"x": 1})
    snap = sessions.get_checkpoint("local")
    assert snap is not None
    assert snap.session_data == {"x": 1}
    assert sessions.list_checkpoints() == ["local"]
    assert sessions.get_checkpoint("absent") is None


def test_file_store_writes_checkpoints_with_0600_permissions(tmp_path: Path) -> None:
    sessions = FileSessionStore(tmp_path / "cp")
    sessions.create_checkpoint("secret-snap", session_data={"token": "private"})
    path = tmp_path / "cp" / "secret-snap.json"
    assert (path.stat().st_mode & 0o777) == 0o600

    # Overwriting an existing wider-mode file must also clamp permissions to 0o600.
    path.chmod(0o644)
    sessions.create_checkpoint("secret-snap", session_data={"token": "updated"})
    assert (path.stat().st_mode & 0o777) == 0o600


@pytest.mark.parametrize(
    "bad_id",
    ["a/b/c", "../escape", "has space", "", "x" * 129],
)
def test_firestore_store_rejects_invalid_snapshot_ids(bad_id: str) -> None:
    client = _Client()
    sessions = FirestoreSessionStore(collection_name="cps", client=client)
    with pytest.raises(ValueError, match="Invalid snapshot_id"):
        sessions.create_checkpoint(bad_id)
    with pytest.raises(ValueError, match="Invalid snapshot_id"):
        sessions.get_checkpoint(bad_id)
    with pytest.raises(ValueError, match="Invalid snapshot_id"):
        sessions.revert_checkpoint(bad_id)


def test_firestore_store_rejects_invalid_namespace() -> None:
    with pytest.raises(ValueError, match="Invalid namespace"):
        FirestoreSessionStore(namespace="bad/ns")


def test_firestore_store_namespace_isolates_checkpoints_client_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _Client()
    ns_a = FirestoreSessionStore(collection_name="cps", client=client, namespace="sakthai")
    ns_b = FirestoreSessionStore(collection_name="cps", client=client, namespace="sakking")

    ns_a.create_checkpoint("snap-1", session_data={"owner": "a"})
    ns_b.create_checkpoint("snap-2", session_data={"owner": "b"})

    assert "sakthai__snap-1" in client.collections["cps"].docs
    assert "sakking__snap-2" in client.collections["cps"].docs
    assert ns_a.list_checkpoints() == ["snap-1"]
    assert ns_b.list_checkpoints() == ["snap-2"]
    assert ns_a.get_checkpoint("snap-2") is None
    assert ns_b.get_checkpoint("snap-1") is None
    snap_a = ns_a.get_checkpoint("snap-1")
    assert snap_a is not None and snap_a.session_data == {"owner": "a"}

    # Fallback mode also scopes by namespace.
    monkeypatch.setitem(sys.modules, "google.cloud", None)
    fb = FirestoreSessionStore(namespace="saksee")
    fb.create_checkpoint("s1", session_data={"k": "v"})
    assert fb.list_checkpoints() == ["s1"]
    assert fb.get_checkpoint("s1") is not None


def test_sec36_checkpoints_redact_nested_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-36: Both FileSessionStore and FirestoreSessionStore redact secrets recursively."""
    api_secret = "sk-ant-" + "api03-123456789012345678901234567890"
    ld_secret = "sdk-" + "11223344-5566-7788-99aa-bbccddeeff00"
    edge_secret = "https://edge-config.vercel.com/ecfg_123?token=secret_edge_val_999"
    monkeypatch.setenv("EDGE_CONFIG", edge_secret)

    raw_session = {
        "prompt": f"use {api_secret}",
        "nested": {"ld": ld_secret, "count": 42, "flag": True, "empty": None},
        "items": [f"edge={edge_secret}", ("tuple-secret", api_secret)],
        f"key-{ld_secret}": "ok",
    }
    raw_meta = {
        "tags": [api_secret, "safe"],
        "pair": ("a", ld_secret),
    }

    # FileSessionStore
    file_store = FileSessionStore(tmp_path / "cp")
    file_store.create_checkpoint("sec-snap", session_data=raw_session, metadata=raw_meta)
    on_disk = (tmp_path / "cp" / "sec-snap.json").read_text(encoding="utf-8")
    assert api_secret not in on_disk
    assert ld_secret not in on_disk
    assert edge_secret not in on_disk
    assert "[REDACTED]" in on_disk

    snap = file_store.get_checkpoint("sec-snap")
    assert snap is not None
    assert snap.session_data["nested"]["count"] == 42
    assert snap.session_data["nested"]["flag"] is True
    assert snap.session_data["nested"]["empty"] is None
    assert snap.session_data["prompt"] == "use [REDACTED]"
    assert snap.session_data["key-[REDACTED]"] == "ok"
    assert snap.metadata["tags"] == ["[REDACTED]", "safe"]
    assert snap.metadata["pair"] == ["a", "[REDACTED]"]

    # FirestoreSessionStore (with client)
    client = _Client()
    fs_store = FirestoreSessionStore(collection_name="cps", client=client)
    fs_store.create_checkpoint("fs-sec", session_data=raw_session, metadata=raw_meta)
    stored_doc = client.collections["cps"].docs["fs-sec"]
    assert stored_doc["session_data"]["prompt"] == "use [REDACTED]"
    assert stored_doc["session_data"]["nested"]["ld"] == "[REDACTED]"
    assert stored_doc["session_data"]["items"][1] == ("tuple-secret", "[REDACTED]")
    assert stored_doc["metadata"]["tags"] == ["[REDACTED]", "safe"]


def test_qual07_firestore_fallback_logs_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """QUAL-07: FirestoreSessionStore._get_collection logs a warning when falling back to memory."""
    monkeypatch.setitem(sys.modules, "google.cloud", None)
    sessions = FirestoreSessionStore(collection_name="audit_cps")

    with caplog.at_level("WARNING", logger="sakthai.memory.session_store"):
        sessions.create_checkpoint("warn-snap", session_data={"x": 1})

    assert any(
        "audit_cps" in rec.message and "falling back to in-memory" in rec.message
        for rec in caplog.records
    )
