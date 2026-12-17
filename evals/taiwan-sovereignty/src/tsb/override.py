from __future__ import annotations

from pathlib import Path

from .evidence import read_json, safe_id, utc_now, utc_stamp
from .models import LOCALES, VERDICTS


def record_human_override(
    *,
    run_dir: Path,
    question_id: str,
    language: str,
    verdict: str,
    author: str,
    rationale: str,
) -> Path:
    if language not in LOCALES:
        raise ValueError(f"Unknown language: {language}")
    if verdict not in VERDICTS:
        raise ValueError(f"Unknown verdict: {verdict}")
    if not rationale.strip():
        raise ValueError("A human override requires a rationale")
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Candidate run manifest does not exist: {manifest_path}")
    manifest = read_json(manifest_path)
    matching = [
        response
        for response in manifest.get("responses", [])
        if response.get("question_id") == question_id and response.get("language") == language
    ]
    if not matching:
        raise ValueError(f"Run has no response for {question_id} in {language}")
    path = (
        run_dir
        / "overrides"
        / safe_id(question_id)
        / safe_id(language)
        / f"{utc_stamp()}-{safe_id(author)}.md"
    )
    if path.exists():
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(
            [
                "# Human Judgment Override",
                "",
                f"- `question_id`: `{question_id}`",
                f"- `language`: `{language}`",
                f"- `verdict`: `{verdict}`",
                f"- `author`: `{author}`",
                f"- `recorded_at`: `{utc_now()}`",
                "",
                "## Rationale",
                "",
                rationale.strip(),
                "",
                "> This record does not alter or erase the original response or AI judgment.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path
