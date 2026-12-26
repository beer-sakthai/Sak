"""Session store with checkpoint and snapshot rollback capabilities.

Implements AbstractSessionStore, FileSessionStore, and FirestoreSessionStore
as specified in references/anti-gaming-safeguards.md.
"""

from __future__ import annotations

import json
import logging
import os
import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sakthai.config import redact_secrets, sakthai_home
from sakthai.memory.store import MemoryStore

logger = logging.getLogger(__name__)
_SAFE_DOC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _redact_value(value: Any) -> Any:
    """Recursively redact secrets from all strings inside checkpoint payloads."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {redact_secrets(str(k)): _redact_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    return value


@dataclass
class SessionSnapshot:
    """Checkpoint snapshot holding memory facts, session state, and metadata."""

    snapshot_id: str
    created_at: str
    memory_snapshot: dict[str, Any]
    session_data: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convert snapshot to dictionary representation."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionSnapshot:
        """Create snapshot from dictionary."""
        return cls(
            snapshot_id=data["snapshot_id"],
            created_at=data.get("created_at", datetime.now(UTC).isoformat()),
            memory_snapshot=data.get("memory_snapshot", {}),
            session_data=data.get("session_data", {}),
            metadata=data.get("metadata", {}),
        )


class AbstractSessionStore(ABC):
    """Abstract interface for session checkpoint persistence and rollback."""

    @abstractmethod
    def create_checkpoint(
        self,
        snapshot_id: str,
        memory_store: MemoryStore | None = None,
        session_data: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        """Create and persist a snapshot checkpoint."""

    @abstractmethod
    def revert_checkpoint(
        self,
        snapshot_id: str,
        memory_store: MemoryStore | None = None,
    ) -> bool:
        """Revert memory and session state to the specified snapshot checkpoint."""

    @abstractmethod
    def get_checkpoint(self, snapshot_id: str) -> SessionSnapshot | None:
        """Retrieve snapshot details by ID."""

    @abstractmethod
    def list_checkpoints(self) -> list[str]:
        """List all available snapshot IDs ordered chronologically."""


class FileSessionStore(AbstractSessionStore):
    """Local file-backed session store persisting snapshots to disk."""

    def __init__(self, checkpoints_dir: Path | str | None = None) -> None:
        if checkpoints_dir is None:
            self.checkpoints_dir = sakthai_home() / "checkpoints"
        else:
            self.checkpoints_dir = Path(checkpoints_dir)
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)

    def _snapshot_path(self, snapshot_id: str) -> Path:
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in snapshot_id)
        return self.checkpoints_dir / f"{safe_id}.json"

    def create_checkpoint(
        self,
        snapshot_id: str,
        memory_store: MemoryStore | None = None,
        session_data: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        mem_snap = memory_store.export_to_dict() if memory_store is not None else {}
        snap = SessionSnapshot(
            snapshot_id=snapshot_id,
            created_at=datetime.now(UTC).isoformat(),
            memory_snapshot=mem_snap,
            session_data=_redact_value(session_data) if session_data else {},
            metadata=_redact_value(metadata) if metadata else {},
        )
        p = self._snapshot_path(snapshot_id)
        payload = json.dumps(snap.to_dict(), indent=2)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.chmod(p, 0o600)
        logger.info("Persisted session checkpoint '%s' to %s", snapshot_id, p)
        return snapshot_id

    def revert_checkpoint(
        self,
        snapshot_id: str,
        memory_store: MemoryStore | None = None,
    ) -> bool:
        snap = self.get_checkpoint(snapshot_id)
        if snap is None:
            logger.warning("Checkpoint '%s' not found for rollback", snapshot_id)
            return False

        if memory_store is not None and snap.memory_snapshot:
            memory_store.import_from_dict(snap.memory_snapshot, mode="replace")
            logger.info("Reverted MemoryStore to snapshot '%s'", snapshot_id)
        return True

    def get_checkpoint(self, snapshot_id: str) -> SessionSnapshot | None:
        p = self._snapshot_path(snapshot_id)
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return SessionSnapshot.from_dict(data)
        except Exception as exc:
            logger.warning("Failed loading snapshot %s: %s", p, exc)
            return None

    def list_checkpoints(self) -> list[str]:
        paths = sorted(self.checkpoints_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
        return [p.stem for p in paths]


class FirestoreSessionStore(AbstractSessionStore):
    """Google Cloud Firestore-backed session store for cloud-native checkpoint persistence."""

    def __init__(
        self,
        collection_name: str = "eval_checkpoints",
        client: Any | None = None,
        namespace: str | None = None,
    ) -> None:
        if namespace is not None and not _SAFE_DOC_ID_RE.fullmatch(namespace):
            raise ValueError(f"Invalid namespace: {namespace!r}")
        self.collection_name = collection_name
        self.namespace = namespace
        self._client = client
        self._in_memory_fallback: dict[str, SessionSnapshot] = {}

    def _doc_id(self, snapshot_id: str) -> str:
        if not _SAFE_DOC_ID_RE.fullmatch(snapshot_id):
            raise ValueError(f"Invalid snapshot_id: {snapshot_id!r}")
        if self.namespace is not None:
            return f"{self.namespace}__{snapshot_id}"
        return snapshot_id

    def _get_collection(self) -> Any | None:
        if self._client is not None:
            return self._client.collection(self.collection_name)
        try:
            from google.cloud import firestore

            self._client = firestore.Client()
            return self._client.collection(self.collection_name)
        except Exception as exc:
            logger.warning(
                "Firestore unavailable for collection '%s' (%s); falling back to in-memory session store",
                self.collection_name,
                exc,
            )
            return None

    def create_checkpoint(
        self,
        snapshot_id: str,
        memory_store: MemoryStore | None = None,
        session_data: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        doc_id = self._doc_id(snapshot_id)
        mem_snap = memory_store.export_to_dict() if memory_store is not None else {}
        snap = SessionSnapshot(
            snapshot_id=snapshot_id,
            created_at=datetime.now(UTC).isoformat(),
            memory_snapshot=mem_snap,
            session_data=_redact_value(session_data) if session_data else {},
            metadata=_redact_value(metadata) if metadata else {},
        )
        col = self._get_collection()
        if col is not None:
            col.document(doc_id).set(snap.to_dict())
        else:
            self._in_memory_fallback[doc_id] = snap
        return snapshot_id

    def revert_checkpoint(
        self,
        snapshot_id: str,
        memory_store: MemoryStore | None = None,
    ) -> bool:
        snap = self.get_checkpoint(snapshot_id)
        if snap is None:
            return False
        if memory_store is not None and snap.memory_snapshot:
            memory_store.import_from_dict(snap.memory_snapshot, mode="replace")
        return True

    def get_checkpoint(self, snapshot_id: str) -> SessionSnapshot | None:
        doc_id = self._doc_id(snapshot_id)
        col = self._get_collection()
        if col is not None:
            doc = col.document(doc_id).get()
            if doc.exists:
                return SessionSnapshot.from_dict(doc.to_dict())
            return None
        return self._in_memory_fallback.get(doc_id)

    def list_checkpoints(self) -> list[str]:
        col = self._get_collection()
        ids = (
            [doc.id for doc in col.stream()]
            if col is not None
            else list(self._in_memory_fallback.keys())
        )
        if self.namespace is not None:
            prefix = f"{self.namespace}__"
            return [doc_id.removeprefix(prefix) for doc_id in ids if doc_id.startswith(prefix)]
        return ids
