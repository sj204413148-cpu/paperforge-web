"""Tenant-isolated file storage abstraction (LocalVolumeBlobStore, S3/OSS ready)."""
from __future__ import annotations

import shutil
from pathlib import Path

from .config import get_data_dir, safe_child_path, sanitize_filename


def _segment(raw: str, fallback: str) -> str:
    return sanitize_filename(raw or fallback, fallback).replace(" ", "_")


class LocalVolumeBlobStore:
    """Stores uploads and exports isolated under {DATA_DIR}/{kind}/{user_id}/{project_id}/{filename}."""

    def _base_kind_dir(self, kind: str) -> Path:
        safe_kind = _segment(kind, "misc")
        d = get_data_dir() / safe_kind
        d.mkdir(parents=True, exist_ok=True)
        return d

    def project_dir(self, kind: str, user_id: str, project_id: str, *, create: bool = True) -> Path:
        base = self._base_kind_dir(kind)
        udir = safe_child_path(base, _segment(user_id, "local"))
        if create:
            udir.mkdir(parents=True, exist_ok=True)
        pdir = safe_child_path(udir, _segment(project_id, "default"))
        if create:
            pdir.mkdir(parents=True, exist_ok=True)
        return pdir

    def target_path(self, kind: str, user_id: str, project_id: str, filename: str, *, create: bool = True) -> Path:
        pdir = self.project_dir(kind, user_id, project_id, create=create)
        return safe_child_path(pdir, filename)

    def save_bytes(self, kind: str, user_id: str, project_id: str, filename: str, data: bytes) -> Path:
        path = self.target_path(kind, user_id, project_id, filename, create=True)
        path.write_bytes(data)
        return path

    def resolve_existing(self, kind: str, user_id: str, project_id: str, filename: str) -> Path | None:
        path = self.target_path(kind, user_id, project_id, filename, create=False)
        if path.exists():
            return path
        # Backwards compatibility with legacy flat local paths (user_id == 'local')
        if user_id == "local":
            legacy = safe_child_path(self._base_kind_dir(kind), filename)
            if legacy.exists():
                return legacy
        return None

    def delete_project_files(self, user_id: str, project_id: str) -> None:
        for kind in ("uploads", "exports"):
            pdir = self.project_dir(kind, user_id, project_id, create=False)
            if pdir.exists():
                shutil.rmtree(pdir, ignore_errors=True)
            if user_id == "local":
                for ext in ("docx", "md"):
                    try:
                        legacy = safe_child_path(self._base_kind_dir(kind), f"{project_id}.{ext}")
                        legacy.unlink(missing_ok=True)
                    except ValueError:
                        pass


blob_store = LocalVolumeBlobStore()
