from __future__ import annotations

import json
import subprocess

import pytest

from urbex_mapping.common.claude_cli import ClaudeCli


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
