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


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước: chống crash ValueError khi JSON cụt, chặn gọi visual/handoff sai thời điểm."""
    refs = list(snapshot.get("refs") or [])
    has_otp = any(str(r.get("autocomplete") or "").strip().lower() == "one-time-code" for r in refs)
    use_vis = bool(route.get("use_visual_decision", False))

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not use_vis)
    model_id = str(route.get("model") or "")
    effort = str(route.get("reasoning_effort") or "default")
    max_tok = route.get("max_output_tokens")
    temp = route.get("temperature")

    repair_hint = ""
    try:
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=model_id,
            reasoning_effort=effort,
            max_output_tokens=max_tok,
            temperature=temp,
            send_image=send_img,
        )
        parsed = _parse_resp(resp)
    except ValueError:
        # LLM trả chuỗi rỗng hoặc JSON bị cụt -> không để sập phòng (HARNESS_ERROR), thử lại 1 lần với reasoning_effort="none"
        parsed = None
        repair_hint = (
            "\n\nLƯU Ý ĐỊNH DẠNG: Lần gọi trước bị cắt cụt hoặc thiếu JSON hợp lệ. "
            "Hãy trả về NGAY 1 JSON object duy nhất, thật ngắn gọn, có khóa \"type\" hợp lệ."
        )

    if parsed is not None:
        atype = parsed.get("type")
        if atype == "visual_triage_shelf" and not use_vis:
            repair_hint = (
                "\n\nLƯU Ý: Trang hiện tại KHÔNG có kệ ảnh mở sẵn (use_visual_decision=false). "
                "TUYỆT ĐỐI không gọi visual_triage_shelf; hãy chọn click_ref / fill_ref / select_ref / check_ref hợp lệ từ interactive_refs."
            )
            parsed = None
        elif atype in ("request_handoff", "handoff") and not has_otp:
            repair_hint = (
                "\n\nLƯU Ý: Trang CHƯA xuất hiện ô nhập mã autocomplete='one-time-code'. "
                "KHÔNG được gọi request_handoff lúc này! Hãy dùng click_ref bấm nút đi tiếp / thanh toán hoặc điền đủ biểu mẫu từ interactive_refs trước."
            )
            parsed = None
        else:
            return parsed

    # Thử sửa đúng 1 lần duy nhất (tổng 2 <= 3 calls/bước), tắt reasoning để chắc chắn không bị cụt JSON
    repair_model = model_id if model_id in ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen") else "gemini-3.5-flash-lite"
    repair_prompt = user_text + (
        repair_hint
        or "\n\nLƯU Ý ĐỊNH DẠNG: Hãy trả về DUY NHẤT 1 JSON object hành động hợp lệ có khóa \"type\"."
    )
    try:
        resp2 = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=repair_prompt,
            model=repair_model,
            reasoning_effort="none",
            max_output_tokens=None,
            temperature=0.0,
            send_image=send_img,
        )
        parsed2 = _parse_resp(resp2)
    except ValueError:
        return {"type": "wait", "reason": "phản hồi LLM chưa tách được JSON hợp lệ — quan sát lại"}

    if parsed2 is not None:
        atype2 = parsed2.get("type")
        if atype2 == "visual_triage_shelf" and not use_vis:
            return {"type": "wait", "reason": "chặn visual_triage_shelf khi chưa có kệ ảnh"}
        if atype2 in ("request_handoff", "handoff") and not has_otp:
            return {"type": "wait", "reason": "chặn request_handoff sớm khi chưa thấy ô one-time-code"}
        return parsed2
    return {"type": "wait", "reason": "không nhận được hành động JSON hợp lệ — quan sát lại"}
