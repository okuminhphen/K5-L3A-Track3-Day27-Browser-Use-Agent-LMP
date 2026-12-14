"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

_VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    """Trích JSON object hợp lệ từ chuỗi trả về khi model kèm văn bản thừa ($0)."""
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:  # noqa: BLE001
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:  # noqa: BLE001
            return None
    return None


def _valid_action(candidate: Any) -> dict[str, Any] | None:
    if not isinstance(candidate, Mapping):
        return None
    act = dict(candidate)
    atype = str(act.get("type") or "").strip()
    if atype not in _VALID_ACTION_TYPES:
        return None
    act["type"] = atype
    return act


def _parse_resp(resp: Any) -> dict[str, Any] | None:
    if not isinstance(resp, Mapping):
        return None
    parsed = _valid_action(resp.get("parsed"))
    if parsed is not None:
        return parsed
    raw_text = str(resp.get("text") or resp.get("raw_text") or "")
    return _valid_action(_extract_json_dict(raw_text))


_PROPAGATE_ERRORS = frozenset({
    "BudgetExceededError", "StepCallCapError", "LLMInfraError", "LLMGraderParamError",
    "TimeoutError", "ConnectionError", "OSError", "URLError",
})


def _shelf_query(query: Any, memory: Any) -> str:
    """Ưu tiên mô tả của model, sau đó đến nội dung tờ dặn đã đọc."""
    def clean(value: Any) -> str:
        if not isinstance(value, str):
            return ""
        return " ".join(value.replace("\x00", " ").split())[:500].rstrip()

    description = clean(query)
    if description or not isinstance(memory, Mapping):
        return description
    notes = memory.get("_room_notes")
    if not isinstance(notes, Mapping):
        return clean(notes)
    for name, body in notes.items():
        if "tờ dặn" in str(name).casefold() and clean(body):
            return clean(body)
    return clean(" ".join(body for body in notes.values() if isinstance(body, str)))


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thử lại đúng một lần khi lỗi yêu cầu, JSON hỏng hoặc hành động sai ngữ cảnh."""
    has_otp = any(
        isinstance(r, Mapping) and str(r.get("autocomplete") or "").strip().lower() == "one-time-code"
        for r in snapshot.get("refs") or []
    )
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    use_vis = bool(route.get("use_visual_decision"))
    can_triage = use_vis and "vision_shelf_result" not in user_text
    model = str(route.get("model") or "")
    fallback = (
        "gemini-2.5-flash-lite" if model in ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")
        else "gemini-3.5-flash-lite"
    )

    hint = ""
    for retry in (False, True):
        try:
            resp = llm_tools["call_chat"](
                system_prompt=sys_p,
                user_text=user_text + hint,
                model=fallback if retry else model,
                reasoning_effort="none" if retry else str(route.get("reasoning_effort") or "default"),
                max_output_tokens=1024 if retry else route.get("max_output_tokens"),
                temperature=0.0 if retry else route.get("temperature"),
                send_image=bool(not retry and not use_vis and route.get("send_image")),
            )
        except Exception as exc:
            if isinstance(exc, OSError) or type(exc).__name__ in _PROPAGATE_ERRORS:
                raise
            if retry:
                return {"type": "wait", "reason": "lỗi gọi model dự phòng, cần quan sát lại"}
            resp = None

        parsed = _parse_resp(resp)
        if parsed is None:
            hint = "\n\nChỉ trả về một JSON hành động ngắn gọn với khóa type hợp lệ."
            continue
        if parsed["type"] == "visual_triage_shelf":
            if not can_triage:
                hint = "\n\nKhông gọi visual_triage_shelf khi kệ chưa mở hoặc đã có kết quả. Chọn hành động khác từ interactive_refs."
                continue
            query = _shelf_query(parsed.get("query"), ctx.get("memory"))
            if not query:
                hint = "\n\nThiếu mô tả cho visual_triage_shelf. Hãy mở đọc tờ dặn trước khi chọn sách."
                continue
            parsed["query"] = query
        if parsed["type"] in ("request_handoff", "handoff") and not has_otp:
            hint = "\n\nChưa có ô one-time-code. Không bàn giao OTP, hãy chọn hành động khác từ interactive_refs."
            continue
        return parsed
    return {"type": "wait", "reason": "chưa có hành động hợp lệ, cần quan sát lại"}
