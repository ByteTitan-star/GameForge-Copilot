"""Offline continuation regression: syntax completion != project acceptance."""

import json

import pytest

from app.forge.build.code_output import parse_code_output
from app.forge.json_envelope import complete_json_object, split_code_fence
from app.forge.llm_continuation import (
    generate_with_continuation,
    has_incomplete_structure,
    is_likely_truncated,
    merge_continuation,
)
from app.llm.provider import LLMCompletion, Usage

FENCE = "```"


def project(files=None, dependencies=None):
    return {
        "format": "project",
        "build": "vite",
        "renderer": "canvas",
        "ui": "none",
        "dependencies": dependencies or [],
        "files": files if files is not None else {"src/main.ts": "const x=1;"},
    }


def wrap(value):
    return FENCE + "json\n" + json.dumps(value, ensure_ascii=False) + "\n" + FENCE


def parse_only(s):
    return parse_code_output(s, default_engine="canvas")


@pytest.mark.parametrize(
    "value",
    [
        project(),
        project({"src/main.ts": "const x = '{[}'; const quote = \"a\\\"b\"; const ticks = '```';"}),
        project(
            {
                "src/main.ts": "export const render = () => ({nested:[{a:1}]});",
                "index.html": "<html><script>some unfinished-looking snippet in a JSON string",
            }
        ),
        project({"src/main.ts": "const value='反斜杠\\与引号\\\"';"}),
    ],
)
def test_complete_bare_and_fenced_json(value):
    raw = json.dumps(value, ensure_ascii=False)
    fenced = wrap(value)
    assert complete_json_object(raw) == complete_json_object(fenced) == value
    assert not has_incomplete_structure(raw)
    assert not has_incomplete_structure(fenced)
    assert parse_only(raw) == parse_only(fenced)
    assert not is_likely_truncated(fenced, output_tokens=10, max_tokens=32768, finish_reason="stop")


@pytest.mark.parametrize(
    "s",
    [
        '{"format":"project","files":{"src/main.ts":"const x = ',
        FENCE + 'json\n{"format":"project","files":{"src/main.ts":"x"}',
        FENCE + 'json\n{"format":"project","files":{"src/main.ts":"x"}}',  # no closing fence
        '{"format":"project","files":{"src/main.ts":"abc\\',
        '{"format":"project","extra":[{"nested":1}',
        '{"format":"project","files":{"src/main.ts":"braces } ] in open value',
        FENCE + 'json\n{"format":"project","files":{"src/main.ts":"x"}}' + FENCE[:2],
    ],
)
def test_true_incomplete(s):
    assert complete_json_object(s) is None
    assert has_incomplete_structure(s)
    assert is_likely_truncated(s, output_tokens=20, max_tokens=32768, finish_reason="stop")


@pytest.mark.parametrize("reason,tokens", [("length", 5), ("max_tokens", 10), ("stop", 32767)])
def test_contradictory_provider_reason_and_ceiling_unchanged(reason, tokens):
    assert is_likely_truncated(
        wrap(project()), output_tokens=tokens, max_tokens=32768, finish_reason=reason
    )


@pytest.mark.parametrize(
    "value",
    [
        project({}),
        project({"index.html": "<html></html>"}),
        project({"src/main.ts": "x"}, dependencies=["bad-unapproved-package"]),
        project({"../escape.ts": "bad"}),
        project({"src/main.ts": 5}),
    ],
)
def test_complete_invalid_schema_goes_to_existing_parser_repair_not_success(value):
    raw = wrap(value)
    assert not has_incomplete_structure(raw)
    assert parse_only(raw).errors


def test_complete_invalid_format_and_bare_malformed_syntax_not_accepted_as_project():
    v = wrap({"format": "garbage", "files": {"src/main.ts": "x"}})
    assert not has_incomplete_structure(v)
    assert parse_only(v).format != "project"
    malformed = '{"format":"project","files":}'
    assert complete_json_object(malformed) is None
    assert parse_only(malformed).format != "project"


def test_fenced_malformed_legacy_parser_still_not_accepted():
    raw = FENCE + 'json\n{"format":"project","files":}\n' + FENCE
    assert complete_json_object(raw) is None
    assert parse_only(raw).format != "project"


def test_real_html_gate_unchanged():
    assert has_incomplete_structure("<html><script>")
    assert not has_incomplete_structure("<html><script></script></html>")
    assert split_code_fence("  " + FENCE + "json\n{}\n" + FENCE + "  ") == ("{}", True, True)


def test_fenced_full_rewrite_replaces_unfinished_piece():
    complete = wrap(project({"src/main.ts": "const v=2;"}))
    assert (
        merge_continuation('{"format":"project","files":{"src/main.ts":"const broken', complete)
        == complete
    )


@pytest.mark.asyncio
async def test_saved_complete_fenced_single_call():
    calls = []
    raw = wrap(project())

    async def llm(system, user):
        calls.append((system, user))
        return LLMCompletion(content=raw, usage=Usage(output_tokens=40), finish_reason="stop")

    got, exhausted = await generate_with_continuation(
        llm, system="system", user_msg="task", max_tokens=32768, max_rounds=3
    )
    assert got == raw and not exhausted and len(calls) == 1


@pytest.mark.asyncio
async def test_explicit_length_still_forces_second_saved_response():
    calls = []
    raw0 = wrap(project({"src/main.ts": "const v=1;"}))
    raw1 = wrap(project({"src/main.ts": "const v=2;"}))

    async def llm(system, user):
        calls.append(user)
        return LLMCompletion(
            content=raw0 if len(calls) == 1 else raw1,
            usage=Usage(output_tokens=40),
            finish_reason="length" if len(calls) == 1 else "stop",
        )

    got, exhausted = await generate_with_continuation(
        llm, system="system", user_msg="task", max_tokens=32768, max_rounds=3
    )
    assert got == raw1 and not exhausted and len(calls) == 2


@pytest.mark.asyncio
async def test_incomplete_not_salvaged_into_project_success():
    raw = FENCE + 'json\n{"format":"project","files":{"src/main.ts":"unfinished'
    calls = []

    async def llm(system, user):
        calls.append(user)
        return LLMCompletion(content=raw, usage=Usage(output_tokens=20), finish_reason="stop")

    result, exhausted = await generate_with_continuation(
        llm, system="system", user_msg="task", max_tokens=32768, max_rounds=1
    )
    assert exhausted and len(calls) == 2
