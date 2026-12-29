"""Code 阶段 LLM 输出截断检测与续写。

#159 上下文策略（详见 continuation_context.py）：
- 无截断 happy path 单次调用，零额外开销；
- 截断后续写轮优先全量携带（≤48k chars），超限给头部锚点+符号映射+括号栈+24k 尾窗；
- 耗尽仍抛 OUTPUT_TRUNCATED_ERROR → 子图 retry/diagnose 契约不变。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import settings
from app.forge.json_envelope import complete_json_object, split_code_fence
from app.llm.provider import LLMCompletion

_LENGTH_FINISH_REASONS = frozenset({"length", "max_tokens"})

_CONTINUATION_NOTICE = (
    "【输出截断续写】\n"
    "上一段生成因 token 上限被截断。请从下列已生成内容的末尾无缝继续，"
    "补全至完整可运行产物。\n"
    "要求：\n"
    "1. 不要重复已生成部分\n"
    "2. 只输出需要追加的剩余内容（从截断处继续）\n"
    "3. 若为 HTML，必须补全至 </html> 并确保 init() 等入口可执行\n"
    "4. 若为 project JSON，必须补全闭合括号并包含完整 files"
)

OUTPUT_TRUNCATED_ERROR = "OUTPUT_TRUNCATED: LLM output hit token limit after continuation rounds"


class OutputTruncatedError(Exception):
    """Code/Vite 生成在续写轮次耗尽后仍被截断。"""

    def __init__(self, message: str = OUTPUT_TRUNCATED_ERROR) -> None:
        super().__init__(message)


def is_output_truncated_error(errors: list[str] | None) -> bool:
    if not errors:
        return False
    prefix = "OUTPUT_TRUNCATED:"
    return any(str(e).startswith(prefix) for e in errors)


def is_likely_truncated(
    content: str,
    *,
    output_tokens: int,
    max_tokens: int,
    finish_reason: str | None,
) -> bool:
    """判断是否疑似因 max_tokens 截断。"""
    if finish_reason in _LENGTH_FINISH_REASONS:
        return True
    if max_tokens > 0 and output_tokens >= int(max_tokens * 0.98):
        return True
    return has_incomplete_structure(content)


def _unclosed_json_delimiters(body: str) -> bool:
    """Detect genuinely unfinished JSON without counting braces inside strings."""
    stack: list[str] = []
    in_string = False
    escaped = False
    for char in body:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if not stack or stack[-1] != ("{" if char == "}" else "["):
                # Mismatched delimiters indicate malformed syntax. Existing
                # parser/repair handles it; this is not proof of truncation.
                return False
            stack.pop()
    return in_string or bool(stack)


def has_incomplete_structure(content: str) -> bool:
    text = content.strip()
    if not text:
        return False
    lower = text.lower()
    body, fenced, closed = split_code_fence(text)
    if body.lstrip().startswith("{"):
        if complete_json_object(text) is not None:
            # A complete JSON envelope does not imply valid project schema or
            # compilable files. Existing parse/build/QA still decides that.
            # Do not mistake HTML or escaped braces inside JSON strings for an
            # incomplete outer response.
            return False
        if (fenced and not closed) or _unclosed_json_delimiters(body):
            return True
    if text.startswith("{") or '"format"' in text[:300]:
        try:
            json.loads(text)
        except json.JSONDecodeError:
            if text.count("{") > text.count("}"):
                return True
            if text.count("[") > text.count("]"):
                return True
            if not text.rstrip().endswith("}"):
                return True
    if "<html" in lower or "<!doctype" in lower:
        if "</html>" not in lower:
            return True
        if lower.count("<script") > lower.count("</script"):
            return True
    return False


def _looks_like_full_rewrite(suffix: str) -> bool:
    stripped = suffix.lstrip()
    if not stripped:
        return False
    lower = stripped.lower()
    body, fenced, closed = split_code_fence(stripped)
    if fenced and closed:
        obj = complete_json_object(stripped)
        if obj is not None and "format" in obj:
            # Same full-rewrite semantics as an ordinary project JSON object.
            return True
    return (
        lower.startswith("<!doctype")
        or lower.startswith("<html")
        or (stripped.startswith("{") and '"format"' in stripped[:300])
    )


def merge_continuation(prefix: str, suffix: str, *, max_overlap: int = 500) -> str:
    """拼接续写内容，去除 prefix 尾部与 suffix 头部的重复重叠。"""
    if not suffix:
        return prefix
    if not prefix:
        return suffix
    if _looks_like_full_rewrite(suffix):
        return suffix
    head = prefix.strip()[: min(120, len(prefix))]
    if suffix.strip().startswith(head):
        return suffix
    max_check = min(max_overlap, len(prefix), len(suffix))
    for overlap in range(max_check, 0, -1):
        if prefix[-overlap:] == suffix[:overlap]:
            return prefix + suffix[overlap:]
    return prefix + suffix


def build_continuation_user_msg(
    partial_content: str,
    *,
    context_summary: str | None = None,
    tail_chars: int | None = None,
) -> str:
    """续写轮 user message：仅续写指令 + 可选任务摘要 + 已生成尾部（不含首轮完整 prompt）。"""
    from app.forge.continuation_context import continuation_sections

    parts = [_CONTINUATION_NOTICE]
    if context_summary:
        parts.append(f"【任务摘要】\n{context_summary.strip()}")
    if len(partial_content) <= settings.llm_continuation_full_load_chars:
        parts.append(f"【已生成内容（完整，从此处继续）】\n{partial_content}")
        return "\n\n".join(parts)

    sections = continuation_sections(partial_content, tail_chars=tail_chars)
    if sections.symbols:
        parts.append(
            "【已定义符号/文件结构（只可引用，不得重复定义）】\n" + "\n".join(sections.symbols)
        )
    if sections.bracket:
        parts.append(f"【未闭合结构（先补齐这些）】\n{sections.bracket}")
    if sections.head:
        parts.append(f"【内容头部锚点】\n{sections.head}")
    parts.append(f"【已生成内容末尾（从此处继续）】\n{sections.tail}")
    return "\n\n".join(parts)


async def generate_with_continuation(
    llm_call: Callable[[str, str], Awaitable[LLMCompletion]],
    *,
    system: str,
    user_msg: str,
    max_tokens: int | None = None,
    max_rounds: int | None = None,
    context_summary: str | None = None,
) -> tuple[str, bool]:
    """带截断续写的 LLM 生成。返回 (content, truncated_exhausted)。"""
    limit = max_tokens if max_tokens is not None else settings.llm_code_max_tokens
    rounds = max_rounds if max_rounds is not None else settings.llm_continuation_max_rounds
    accumulated = ""
    current_user = user_msg
    last_result: LLMCompletion | None = None

    for round_idx in range(rounds + 1):
        last_result = await llm_call(system, current_user)
        piece = last_result.content
        accumulated = piece if round_idx == 0 else merge_continuation(accumulated, piece)
        if not is_likely_truncated(
            accumulated,
            output_tokens=last_result.usage.output_tokens,
            max_tokens=limit,
            finish_reason=last_result.finish_reason,
        ):
            return accumulated, False
        if round_idx >= rounds:
            return accumulated, True
        current_user = build_continuation_user_msg(
            accumulated,
            context_summary=context_summary,
        )

    assert last_result is not None
    return accumulated, True


async def generate_code_output(
    ctx: Any,
    system: str,
    user_msg: str,
    *,
    context_summary: str | None = None,
    emit_delta: bool = False,
    kind: str | None = None,
) -> tuple[str, bool]:
    """Code 阶段专用：高 max_tokens + 截断续写。返回 (content, truncated_exhausted)。"""
    from app.forge.guard import run_streamed_llm_result
    from app.llm import client as llm_client

    max_tokens = settings.llm_code_max_tokens
    phase = "code"
    llm_kind = kind or phase

    async def llm_once(sys: str, usr: str) -> LLMCompletion:
        if settings.stream_enabled:
            return await run_streamed_llm_result(
                ctx,
                sys,
                usr,
                phase=phase,
                emit_delta=emit_delta,
                kind=llm_kind,
                max_tokens=max_tokens,
            )
        result, _prov = await llm_client.call_llm(
            ctx.s,
            ctx.r,
            ctx.run.user_id,
            ctx.run.llm_config_id,
            sys,
            usr,
            game_id=ctx.game.id,
            run_id=ctx.run.id,
            kind=llm_kind,
            max_tokens=max_tokens,
        )
        return result

    return await generate_with_continuation(
        llm_once,
        system=system,
        user_msg=user_msg,
        max_tokens=max_tokens,
        context_summary=context_summary,
    )
