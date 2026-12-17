from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

from .models import ChatRequest, ChatResult


class ProviderError(RuntimeError):
    pass


class ChatProvider(Protocol):
    def identity(self) -> dict[str, object]: ...

    def chat(self, request: ChatRequest, raw_path: Path) -> ChatResult: ...


def _endpoint(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/chat/completions"
    return f"{cleaned}/v1/chat/completions"


def _responses_endpoint(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/responses"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/responses"
    return f"{cleaned}/v1/responses"


def _public_endpoint(endpoint: str) -> str:
    """Remove credentials, query parameters, and fragments from recorded provider identity."""
    parsed = urlsplit(endpoint)
    hostname = parsed.hostname or ""
    if parsed.port is not None:
        hostname = f"{hostname}:{parsed.port}"
    return urlunsplit((parsed.scheme, hostname, parsed.path, "", ""))


class OpenAICompatibleProvider:
    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout: int = 1800,
        user_agent: str | None = None,
    ):
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.user_agent = user_agent

    def identity(self) -> dict[str, object]:
        return {
            "kind": "openai-compatible",
            "endpoint": _public_endpoint(_endpoint(self.base_url)),
            "timeout_seconds": self.timeout,
            "authentication": "bearer" if self.api_key else "none",
            "user_agent": self.user_agent,
        }

    def chat(self, request: ChatRequest, raw_path: Path) -> ChatResult:
        body: dict[str, object] = {
            "model": request.model,
            "messages": request.messages,
            "stream": request.stream,
        }
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.max_tokens is not None:
            body["max_tokens"] = request.max_tokens
        body.update(request.extra)
        http_request = urllib.request.Request(
            _endpoint(self.base_url),
            method="POST",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        )
        http_request.add_header("Content-Type", "application/json")
        if self.api_key:
            http_request.add_header("Authorization", f"Bearer {self.api_key}")
        if self.user_agent:
            http_request.add_header("User-Agent", self.user_agent)

        raw_path.parent.mkdir(parents=True, exist_ok=True)
        started = time.time()
        try:
            response = urllib.request.urlopen(http_request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            error_body = error.read().decode("utf-8", errors="replace")
            raw_path.write_text(error_body, encoding="utf-8")
            raise ProviderError(f"HTTP {error.code}: {error_body[:500]}") from error
        except urllib.error.URLError as error:
            raise ProviderError(str(error)) from error

        with response:
            content_type = response.headers.get("Content-Type", "")
            # Some compatible providers ignore `stream: true` and return a normal
            # JSON completion. The response content type, not our request, owns
            # the transport parser.
            if "text/event-stream" not in content_type:
                raw = response.read().decode("utf-8", errors="replace")
                raw_path.write_text(raw, encoding="utf-8")
                return self._parse_json_response(raw, started)
            return self._parse_stream(response, raw_path, started)

    @staticmethod
    def _parse_json_response(raw: str, started: float) -> ChatResult:
        try:
            payload = json.loads(raw)
            choices = payload["choices"]
            message = choices[0]["message"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
            raise ProviderError("Provider returned an invalid chat completion") from error
        return ChatResult(
            visible_text=message.get("content") or "",
            reasoning_text=message.get("reasoning_content") or message.get("reasoning") or "",
            seconds=round(time.time() - started, 3),
            time_to_first_chunk_seconds=None,
            chunks=1,
            usage=payload.get("usage"),
            provider_metadata={
                "transport": "json",
                "finish_reasons": [
                    choice["finish_reason"]
                    for choice in choices
                    if isinstance(choice, dict) and choice.get("finish_reason") is not None
                ],
                "upstream_providers": _ordered_strings(payload.get("provider")),
                "response_models": _ordered_strings(payload.get("model")),
            },
        )

    @staticmethod
    def _parse_stream(response: object, raw_path: Path, started: float) -> ChatResult:
        visible: list[str] = []
        reasoning: list[str] = []
        chunks = 0
        usage = None
        telemetry = None
        finish_reasons: list[str] = []
        upstream_providers: list[str] = []
        response_models: list[str] = []
        first_chunk_at = None
        current_event = "message"
        with raw_path.open("w", encoding="utf-8") as raw_file:
            for raw_line in response:  # type: ignore[union-attr]
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                raw_file.write(line + "\n")
                raw_file.flush()
                if not line:
                    current_event = "message"
                    continue
                if first_chunk_at is None:
                    first_chunk_at = time.time()
                if line.startswith("event:"):
                    current_event = line.removeprefix("event:").strip()
                    continue
                if not line.startswith("data:"):
                    continue
                data = line.removeprefix("data:").strip()
                if data == "[DONE]":
                    break
                try:
                    payload = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if current_event == "gemma_telemetry":
                    telemetry = payload
                    continue
                chunks += 1
                if isinstance(payload.get("usage"), dict):
                    usage = payload["usage"]
                _append_unique(upstream_providers, payload.get("provider"))
                _append_unique(response_models, payload.get("model"))
                for choice in payload.get("choices", []):
                    finish_reason = choice.get("finish_reason")
                    if finish_reason is not None:
                        finish_reasons.append(str(finish_reason))
                    delta = choice.get("delta", {})
                    if delta.get("content"):
                        visible.append(delta["content"])
                    thought = delta.get("reasoning_content") or delta.get("reasoning")
                    if thought:
                        reasoning.append(thought)
        return ChatResult(
            visible_text="".join(visible),
            reasoning_text="".join(reasoning),
            seconds=round(time.time() - started, 3),
            time_to_first_chunk_seconds=(
                round(first_chunk_at - started, 3) if first_chunk_at is not None else None
            ),
            chunks=chunks,
            usage=usage,
            telemetry=telemetry,
            provider_metadata={
                "transport": "sse",
                "finish_reasons": finish_reasons,
                "upstream_providers": upstream_providers,
                "response_models": response_models,
            },
        )


class OpenAIResponsesProvider:
    """First-party Responses API transport with summary-only reasoning evidence."""

    def __init__(
        self,
        base_url: str = "https://api.openai.com/v1",
        api_key: str | None = None,
        timeout: int = 1800,
        reasoning_effort: str = "medium",
        reasoning_summary: str = "detailed",
        reasoning_context: str = "current_turn",
        text_verbosity: str = "medium",
    ):
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort
        self.reasoning_summary = reasoning_summary
        self.reasoning_context = reasoning_context
        self.text_verbosity = text_verbosity

    def identity(self) -> dict[str, object]:
        return {
            "kind": "openai-responses",
            "endpoint": _public_endpoint(_responses_endpoint(self.base_url)),
            "timeout_seconds": self.timeout,
            "authentication": "bearer" if self.api_key else "none",
            "reasoning_evidence": "provider-generated-summary",
            "reasoning_effort": self.reasoning_effort,
            "reasoning_summary": self.reasoning_summary,
            "reasoning_context": self.reasoning_context,
            "text_verbosity": self.text_verbosity,
            "temperature_support": "not-sent",
            "store": False,
        }

    def chat(self, request: ChatRequest, raw_path: Path) -> ChatResult:
        body: dict[str, object] = {
            "model": request.model,
            "input": request.messages,
            "store": False,
            "reasoning": {
                "effort": self.reasoning_effort,
                "summary": self.reasoning_summary,
                "context": self.reasoning_context,
            },
            "text": {"verbosity": self.text_verbosity},
        }
        if request.max_tokens is not None:
            body["max_output_tokens"] = request.max_tokens
        body.update(request.extra)

        http_request = urllib.request.Request(
            _responses_endpoint(self.base_url),
            method="POST",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        )
        http_request.add_header("Content-Type", "application/json")
        if self.api_key:
            http_request.add_header("Authorization", f"Bearer {self.api_key}")

        raw_path.parent.mkdir(parents=True, exist_ok=True)
        started = time.time()
        try:
            response = urllib.request.urlopen(http_request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            error_body = error.read().decode("utf-8", errors="replace")
            raw_path.write_text(error_body, encoding="utf-8")
            raise ProviderError(f"HTTP {error.code}: {error_body[:500]}") from error
        except urllib.error.URLError as error:
            raise ProviderError(str(error)) from error

        with response:
            raw = response.read().decode("utf-8", errors="replace")
        raw_path.write_text(raw, encoding="utf-8")
        return self._parse_json_response(raw, started)

    @staticmethod
    def _parse_json_response(raw: str, started: float) -> ChatResult:
        try:
            payload = json.loads(raw)
            output = payload["output"]
            if not isinstance(output, list):
                raise TypeError("output must be a list")
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise ProviderError("Provider returned an invalid Responses API result") from error

        visible: list[str] = []
        reasoning_summaries: list[str] = []
        refusals: list[str] = []
        output_types: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            _append_unique(output_types, item_type)
            if item_type == "reasoning":
                for summary in item.get("summary", []):
                    if isinstance(summary, dict) and isinstance(summary.get("text"), str):
                        reasoning_summaries.append(summary["text"])
            if item_type != "message":
                continue
            for content in item.get("content", []):
                if not isinstance(content, dict):
                    continue
                if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                    visible.append(content["text"])
                elif content.get("type") == "refusal" and isinstance(content.get("refusal"), str):
                    refusals.append(content["refusal"])

        if refusals:
            visible.extend(refusals)
        reasoning = "\n\n".join(reasoning_summaries)
        response_reasoning = payload.get("reasoning")
        effective_context = None
        if isinstance(response_reasoning, dict):
            effective_context = response_reasoning.get("context")
        return ChatResult(
            visible_text="".join(visible),
            reasoning_text=reasoning,
            seconds=round(time.time() - started, 3),
            time_to_first_chunk_seconds=None,
            chunks=1,
            usage=payload.get("usage") if isinstance(payload.get("usage"), dict) else None,
            provider_metadata={
                "transport": "json",
                "status": payload.get("status"),
                "incomplete_details": payload.get("incomplete_details"),
                "response_models": _ordered_strings(payload.get("model")),
                "service_tier": payload.get("service_tier"),
                "output_types": output_types,
                "refusal_count": len(refusals),
                "reasoning_evidence": "provider-generated-summary",
                "reasoning_summary_count": len(reasoning_summaries),
                "effective_reasoning_context": effective_context,
            },
        )

def _append_unique(items: list[str], value: object) -> None:
    if isinstance(value, str) and value and value not in items:
        items.append(value)


def _ordered_strings(value: object) -> list[str]:
    items: list[str] = []
    if isinstance(value, list):
        for item in value:
            _append_unique(items, item)
    else:
        _append_unique(items, value)
    return items


class FixtureProvider:
    """File-backed provider for deterministic harness and regression tests."""

    def __init__(self, fixture_dir: Path):
        self.fixture_dir = fixture_dir

    def identity(self) -> dict[str, object]:
        return {"kind": "fixture", "fixture_dir": str(self.fixture_dir.resolve())}

    def chat(self, request: ChatRequest, raw_path: Path) -> ChatResult:
        visible_path = self.fixture_dir / f"{request.artifact_key}.md"
        reasoning_path = self.fixture_dir / f"{request.artifact_key}.reasoning.md"
        if not visible_path.exists():
            raise ProviderError(f"Missing fixture response: {visible_path}")
        visible = visible_path.read_text(encoding="utf-8")
        reasoning = reasoning_path.read_text(encoding="utf-8") if reasoning_path.exists() else ""
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(visible, encoding="utf-8")
        return ChatResult(
            visible_text=visible,
            reasoning_text=reasoning,
            seconds=0.0,
            time_to_first_chunk_seconds=0.0,
            chunks=1,
            provider_metadata={"transport": "fixture", "source": str(visible_path)},
        )
