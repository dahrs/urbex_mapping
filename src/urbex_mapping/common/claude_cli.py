"""Ask Claude about text + images through the `claude` CLI (`claude -p`), on the user's subscription.

Chosen over the API so there's no per-token bill (ROADMAP §8); the trade-off is that calls share the
interactive usage quota. Images go in as base64 blocks of one stream-json user message. Each call is
a fresh process run from a neutral directory, so no project CLAUDE.md leaks into the prompt.
"""

from __future__ import annotations

import base64
import json
import logging
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel

log = logging.getLogger(__name__)

Runner = Callable[[list[str], str, float], subprocess.CompletedProcess[str]]
# The CLI's --effort levels (reasoning budget).
Effort = Literal["low", "medium", "high", "xhigh", "max"]

# Quota/overload wording seen from the CLI (cf. `claude --help`, --fallback-model). Waiting fixes these;
# auth errors are left out on purpose: those are configuration bugs.
_USAGE_LIMIT_MARKERS = ("usage limit", "session limit", "rate limit", "overloaded", "529", "credit balance")


class ClaudeReply(BaseModel):
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    duration_ms: int


class LlmClient(Protocol):
    @property
    def model(self) -> str: ...

    def ask(self, text: str, images: Sequence[bytes] = (), *, system: str | None = None) -> ClaudeReply: ...


def _run(cmd: list[str], stdin: str, timeout_s: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, input=stdin, capture_output=True, text=True, timeout=timeout_s, cwd=tempfile.gettempdir(), check=False
    )


class DeadlineReached(Exception):  # noqa: N818 — a planned stop, not an error
    """A run's `--until` time came: no further call is made (cached replies still replay)."""


def media_type(image: bytes) -> str:
    """PNG or JPEG, from the file's magic bytes (the API rejects a block whose declared type is wrong)."""
    if image.startswith(b"\x89PNG"):
        return "image/png"
    if image.startswith(b"\xff\xd8"):
        return "image/jpeg"
    raise ValueError("image is neither PNG nor JPEG")


class ClaudeCli:
    def __init__(
        self,
        model: str,
        *,
        effort: Effort | None = None,
        timeout_s: float = 900.0,
        usage_limit_wait_s: float = 3600.0,
        max_usage_limit_waits: int = 24,
        runner: Runner = _run,
        sleep: Callable[[float], None] = time.sleep,
        deadline: datetime | None = None,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        """`deadline` (local time): no call starts after it, and no usage-limit wait runs past it."""
        self._model = model
        self._effort = effort
        self._timeout_s = timeout_s
        self._usage_limit_wait_s = usage_limit_wait_s
        self._max_usage_limit_waits = max_usage_limit_waits
        self._runner = runner
        self._sleep = sleep
        self._deadline = deadline
        self._now = now

    @property
    def model(self) -> str:
        """Model alias plus effort when set — part of cache keys and stage_version, so they never mix."""
        return self._model if self._effort is None else f"{self._model}/effort:{self._effort}"

    def ask(self, text: str, images: Sequence[bytes] = (), *, system: str | None = None) -> ClaudeReply:
        """One stateless call. `images` are PNG or JPEG bytes, sent before the text; `system` is appended to
        the CLI's system prompt. Raises DeadlineReached instead of starting after the deadline."""
        self._check_deadline(0)
        content: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": media_type(image), "data": base64.b64encode(image).decode()},
            }
            for image in images
        ]
        content.append({"type": "text", "text": text})
        stdin = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
        cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
        cmd += ["--model", self._model, "--restricted", "--disable-slash-commands"]
        if self._effort is not None:
            cmd += ["--effort", self._effort]
        if system is not None:
            cmd += ["--append-system-prompt", system]

        for _ in range(self._max_usage_limit_waits + 1):
            proc = self._runner(cmd, stdin, self._timeout_s)
            result = _result_event(proc.stdout)
            if result is not None and not result.get("is_error") and proc.returncode == 0:
                usage: dict[str, Any] = result.get("usage") or {}
                return ClaudeReply(
                    text=str(result.get("result") or ""),
                    model=self.model,
                    input_tokens=sum(
                        int(usage.get(k) or 0)
                        for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
                    ),
                    output_tokens=int(usage.get("output_tokens") or 0),
                    duration_ms=int(result.get("duration_ms") or 0),
                )
            message = str((result or {}).get("result") or "") + " " + proc.stderr
            # A failure with no message at all has so far always been a quota cut-off, not a bug.
            if not message.strip() or any(m in message.lower() for m in _USAGE_LIMIT_MARKERS):
                self._check_deadline(self._usage_limit_wait_s)
                log.warning(
                    "claude usage limit/overload, retrying in %.0f s: %s", self._usage_limit_wait_s, message[:200]
                )
                self._sleep(self._usage_limit_wait_s)
                continue
            raise RuntimeError(f"claude -p failed (exit {proc.returncode}): {message.strip()[:500]}")
        raise RuntimeError(f"claude usage limit still hit after {self._max_usage_limit_waits} waits")

    def _check_deadline(self, wait_s: float) -> None:
        if self._deadline is not None and self._now().timestamp() + wait_s >= self._deadline.timestamp():
            raise DeadlineReached(f"stopping before {self._deadline:%Y-%m-%d %H:%M}")


def _result_event(stdout: str) -> dict[str, Any] | None:
    for line in reversed(stdout.splitlines()):
        if not line.strip():
            continue
        event: dict[str, Any] = json.loads(line)
        if event.get("type") == "result":
            return event
    return None


def parse_json_object(text: str) -> dict[str, Any]:
    """The outermost {...} in the reply — tolerates a stray code fence or sentence around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"no JSON object in LLM reply: {text[:200]!r}")
    parsed: dict[str, Any] = json.loads(text[start : end + 1])
    return parsed
