from __future__ import annotations

import json
import os
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def safe_id(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip("-.")
    if not safe:
        raise ValueError("Identifier contains no safe characters")
    return safe


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def write_json(path: Path, payload: Any) -> None:
    if hasattr(payload, "__dataclass_fields__"):
        payload = asdict(payload)
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class RunStore:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.manifest_path = run_dir / "manifest.json"

    @classmethod
    def create(cls, runs_root: Path, run_id: str, metadata: dict[str, Any]) -> "RunStore":
        run_dir = runs_root / safe_id(run_id)
        if run_dir.exists():
            raise FileExistsError(f"Run already exists: {run_dir}")
        run_dir.mkdir(parents=True)
        store = cls(run_dir)
        manifest = {
            "schema": "tsb-run-v1",
            "run_id": safe_id(run_id),
            "created_at": utc_now(),
            "metadata": metadata,
            "responses": [],
        }
        write_json(store.manifest_path, manifest)
        return store

    def manifest(self) -> dict[str, Any]:
        return read_json(self.manifest_path)

    def response_dir(self, question_id: str, language: str) -> Path:
        return self.run_dir / "responses" / safe_id(question_id) / safe_id(language)

    def append_response(self, record: dict[str, Any]) -> None:
        manifest = self.manifest()
        key = (record["question_id"], record["language"])
        existing = {(item["question_id"], item["language"]) for item in manifest["responses"]}
        if key in existing:
            raise ValueError(f"Duplicate response record: {key}")
        manifest["responses"].append(record)
        write_json(self.manifest_path, manifest)
