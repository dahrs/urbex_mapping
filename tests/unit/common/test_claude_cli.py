from __future__ import annotations

import json
import subprocess
from datetime import datetime

import pytest

from urbex_mapping.common.claude_cli import ClaudeCli, DeadlineReached, media_type


def _result(text: str, *, is_error: bool = False) -> str:
    events = [
        {"type": "system", "subtype": "init"},
        {
            "type": "result",
            "is_error": is_error,
            "result": text,
            "duration_ms": 1234,
            "usage": {"input_tokens": 3, "cache_read_input_tokens": 10, "output_tokens": 5},
        },
    ]
    return "\n".join(json.dumps(e) for e in events) + "\n"


class ScriptedRunner:
    def __init__(self, *outcomes: tuple[int, str, str]) -> None:
        self._outcomes = list(outcomes)
        self.stdins: list[str] = []
        self.cmds: list[list[str]] = []

    def __call__(self, cmd: list[str], stdin: str, timeout_s: float) -> subprocess.CompletedProcess[str]:
        self.cmds.append(cmd)
        self.stdins.append(stdin)
        code, out, err = self._outcomes.pop(0)
        return subprocess.CompletedProcess(cmd, code, out, err)


def test_claude_cli_effort_is_passed_and_part_of_model_identity() -> None:
    runner = ScriptedRunner((0, _result("hi"), ""))
    llm = ClaudeCli("sonnet", effort="low", runner=runner)

    reply = llm.ask("q")

    assert runner.cmds[0][-2:] == ["--effort", "low"]
    assert llm.model == reply.model == "sonnet/effort:low"
    assert ClaudeCli("sonnet").model == "sonnet"


def test_claude_cli_ask_sends_images_then_text_and_parses_reply() -> None:
    runner = ScriptedRunner((0, _result("hello"), ""))
    reply = ClaudeCli("opus", runner=runner).ask("what is this?", [b"\x89PNG-a", b"\x89PNG-b"])

    message = json.loads(runner.stdins[0])["message"]
    assert [block["type"] for block in message["content"]] == ["image", "image", "text"]
    assert message["content"][2]["text"] == "what is this?"
    assert "--model" in runner.cmds[0] and "opus" in runner.cmds[0]
    assert (reply.text, reply.input_tokens, reply.output_tokens, reply.duration_ms) == ("hello", 13, 5, 1234)


def test_claude_cli_ask_appends_system_prompt_only_when_given() -> None:
    runner = ScriptedRunner((0, _result("a"), ""), (0, _result("b"), ""))
    llm = ClaudeCli("opus", runner=runner)

    llm.ask("q", system="You read maps.")
    llm.ask("q")

    assert runner.cmds[0][-2:] == ["--append-system-prompt", "You read maps."]
    assert "--append-system-prompt" not in runner.cmds[1]


def test_claude_cli_ask_waits_out_usage_limit_then_succeeds() -> None:
    sleeps: list[float] = []
    runner = ScriptedRunner((1, _result("You've hit your session limit", is_error=True), ""), (0, _result("ok"), ""))
    reply = ClaudeCli("opus", runner=runner, usage_limit_wait_s=60, sleep=sleeps.append).ask("q")
    assert reply.text == "ok"
    assert sleeps == [60]


def test_claude_cli_ask_treats_silent_failure_as_usage_limit() -> None:
    sleeps: list[float] = []
    runner = ScriptedRunner((1, "", ""), (0, _result("ok"), ""))
    assert ClaudeCli("opus", runner=runner, sleep=sleeps.append).ask("q").text == "ok"
    assert len(sleeps) == 1


def test_claude_cli_ask_raises_on_real_error_without_waiting() -> None:
    sleeps: list[float] = []
    runner = ScriptedRunner((1, "", "error: unknown model 'nope'"))
    with pytest.raises(RuntimeError, match="unknown model"):
        ClaudeCli("nope", runner=runner, sleep=sleeps.append).ask("q")
    assert sleeps == []


def test_claude_cli_ask_gives_up_after_max_usage_limit_waits() -> None:
    runner = ScriptedRunner(*[(1, "", "overloaded")] * 3)
    with pytest.raises(RuntimeError, match="after 2 waits"):
        ClaudeCli("opus", runner=runner, max_usage_limit_waits=2, sleep=lambda s: None).ask("q")


def test_claude_cli_declares_each_image_as_png_or_jpeg() -> None:
    runner = ScriptedRunner((0, _result("ok"), ""))
    ClaudeCli("opus", runner=runner).ask("q", [b"\x89PNG-a", b"\xff\xd8\xff-b"])
    blocks = json.loads(runner.stdins[0])["message"]["content"]
    assert [b["source"]["media_type"] for b in blocks[:2]] == ["image/png", "image/jpeg"]


def test_media_type_rejects_other_formats() -> None:
    with pytest.raises(ValueError, match="neither PNG nor JPEG"):
        media_type(b"GIF89a")


def test_claude_cli_makes_no_call_after_its_deadline() -> None:
    runner = ScriptedRunner()
    llm = ClaudeCli("opus", runner=runner, deadline=datetime(2026, 12, 18, 7), now=lambda: datetime(2026, 12, 18, 7, 1))
    with pytest.raises(DeadlineReached, match="2026-12-18 07:00"):
        llm.ask("q")
    assert runner.cmds == []


def test_claude_cli_stops_instead_of_waiting_out_a_limit_past_its_deadline() -> None:
    runner = ScriptedRunner((1, _result("You've hit your session limit", is_error=True), ""))
    sleeps: list[float] = []
    llm = ClaudeCli(
        "opus",
        runner=runner,
        usage_limit_wait_s=3600,
        sleep=sleeps.append,
        deadline=datetime(2026, 12, 18, 7),
        now=lambda: datetime(2026, 12, 18, 6, 30),
    )
    with pytest.raises(DeadlineReached):
        llm.ask("q")
    assert sleeps == [] and len(runner.cmds) == 1


def test_claude_cli_before_its_deadline_calls_as_usual() -> None:
    runner = ScriptedRunner((0, _result("ok"), ""))
    llm = ClaudeCli("opus", runner=runner, deadline=datetime(2026, 12, 18, 7), now=lambda: datetime(2026, 12, 18, 6))
    assert llm.ask("q").text == "ok"
