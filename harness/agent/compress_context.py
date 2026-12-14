"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

_MAX_PROMPT_CHARS = 58_000
_KEEP_TRIED_LOG = 8
_TRIED_KEEP_KEYS = ("step", "room", "action_type", "name", "region", "gate_verdict", "ok", "error_code")


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _replace_xml_json_block(prompt: str, tag: str, transform: Any = None) -> str:
    pat = re.compile(rf"<{tag}>\n(.*?)\n</{tag}>", re.DOTALL)
    m = pat.search(prompt)
    if not m:
        return prompt
    raw_body = m.group(1).strip()
    try:
        parsed = json.loads(raw_body)
    except Exception:  # noqa: BLE001
        return prompt
    if transform is not None:
        parsed = transform(parsed)
    compact = _compact_json(parsed)
    return prompt[: m.start()] + f"<{tag}>\n{compact}\n</{tag}>" + prompt[m.end() :]


def _trim_progress_log(prog: Any) -> Any:
    if not isinstance(prog, Mapping):
        return prog
    tried_raw = prog.get("tried_actions_log")
    trimmed_tried: list[dict[str, Any]] = []
    if isinstance(tried_raw, list):
        for entry in tried_raw[-_KEEP_TRIED_LOG:]:
            if isinstance(entry, Mapping):
                slim = {k: entry[k] for k in _TRIED_KEEP_KEYS if k in entry and entry[k] not in ("", None)}
                trimmed_tried.append(slim)
    out = {
        "rooms_completed": list(prog.get("rooms_completed") or []),
        "page_events": dict(prog.get("page_events") or {}),
        "tried_actions_log": trimmed_tried,
    }
    if isinstance(tried_raw, list) and len(tried_raw) > _KEEP_TRIED_LOG:
        out["earlier_actions_omitted"] = len(tried_raw) - _KEEP_TRIED_LOG
    return out


def _compact_unverified_block(prompt: str) -> str:
    pat = re.compile(r"<unverified_hypotheses>\n(.*?)\n</unverified_hypotheses>", re.DOTALL)
    m = pat.search(prompt)
    if not m:
        return prompt
    lines = m.group(1).splitlines()
    if len(lines) < 2:
        return prompt
    header = lines[0]
    body_str = "\n".join(lines[1:]).strip()
    try:
        parsed = json.loads(body_str)
    except Exception:  # noqa: BLE001
        return prompt
    compact = _compact_json(parsed)
    return prompt[: m.start()] + f"<unverified_hypotheses>\n{header}\n{compact}\n</unverified_hypotheses>" + prompt[m.end() :]


def _compact_interactive_refs(prompt: str) -> str:
    marker = "interactive_refs:\n"
    idx = prompt.find(marker)
    if idx < 0:
        return prompt
    end_tag = prompt.find("\n</current_snapshot>", idx)
    if end_tag < 0:
        return prompt
    raw_refs = prompt[idx + len(marker) : end_tag].strip()
    try:
        parsed = json.loads(raw_refs)
    except Exception:  # noqa: BLE001
        return prompt
    if not isinstance(parsed, list):
        return prompt
    lines = [_compact_json(item) for item in parsed]
    replacement = marker + "\n".join(lines)
    return prompt[:idx] + replacement + prompt[end_tag:]


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Nén prompt đầu vào bằng cách lược bỏ khoảng trắng JSON và lịch sử hành động cũ, giữ 100% bằng chứng & refs hiện hành."""
    _ = (snapshot, route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt

    out = default_prompt
    out = _replace_xml_json_block(out, "delegation")
    out = _replace_xml_json_block(out, "progress_log", transform=_trim_progress_log)
    out = _replace_xml_json_block(out, "verified_facts")
    out = _compact_unverified_block(out)
    out = _replace_xml_json_block(out, "route_and_tools")
    out = _compact_interactive_refs(out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()

    if not out or len(out) > _MAX_PROMPT_CHARS:
        return default_prompt[:_MAX_PROMPT_CHARS]
    return out
