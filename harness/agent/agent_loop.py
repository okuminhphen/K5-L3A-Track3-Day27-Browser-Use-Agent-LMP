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


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng `llm_tools`: ưu tiên 1 lần gọi rẻ, chỉ sửa lỗi JSON khi cần (<= 2/3 calls)."""
    _ = snapshot
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    model_id = str(route.get("model") or "")
    effort = str(route.get("reasoning_effort") or "default")
    max_tok = route.get("max_output_tokens")
    temp = route.get("temperature")

    resp = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=user_text,
        model=model_id,
        reasoning_effort=effort,
        max_output_tokens=max_tok,
        temperature=temp,
        send_image=send_img,
    )

    use_vis = bool(route.get("use_visual_decision", False))
    bad_vis_msg = ""

    if isinstance(resp, Mapping):
        parsed = _valid_action(resp.get("parsed"))
        if parsed is None:
            raw_text = str(resp.get("text") or resp.get("raw_text") or "")
            parsed = _valid_action(_extract_json_dict(raw_text))
        if parsed is not None:
            if parsed.get("type") == "visual_triage_shelf" and not use_vis:
                bad_vis_msg = (
                    "\n\nLƯU Ý: Trang hiện tại KHÔNG có kệ ảnh mở sẵn (use_visual_decision=false). "
                    "TUYỆT ĐỐI không gọi visual_triage_shelf; hãy chọn click_ref / fill_ref / select_ref / check_ref / request_handoff từ interactive_refs."
                )
            else:
                return parsed

    # Lượt 1 trả JSON lỗi hoặc gọi visual_triage_shelf sai chỗ -> thử sửa 1 lần duy nhất (tổng 2 <= 3 calls/bước)
    repair_model = model_id if model_id in ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen") else "gemini-3.5-flash-lite"
    repair_prompt = (
        user_text
        + (
            bad_vis_msg
            or "\n\nLƯU Ý ĐỊNH DẠNG: Lần trả lời trước không phải JSON hành động hợp lệ. "
            "Hãy trả về DUY NHẤT 1 JSON object có khóa \"type\" hợp lệ (không thêm giải thích ngoài JSON)."
        )
    )
    resp2 = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=repair_prompt,
        model=repair_model,
        reasoning_effort="low",
        max_output_tokens=512,
        temperature=0.0,
        send_image=send_img,
    )
    if isinstance(resp2, Mapping):
        parsed2 = _valid_action(resp2.get("parsed"))
        if parsed2 is not None:
            return parsed2
        raw_text2 = str(resp2.get("text") or resp2.get("raw_text") or "")
        extracted2 = _valid_action(_extract_json_dict(raw_text2))
        if extracted2 is not None:
            return extracted2
    return None
