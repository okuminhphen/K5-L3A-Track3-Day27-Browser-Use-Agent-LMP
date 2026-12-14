"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

_DOOR_NAME_RE = re.compile(r"^cửa\b|\bsang\s+.+\((?:đang\s*kh[oó]a|kh[oó]a\s*từ)\)", re.IGNORECASE)
_WHEEL_NAME_RE = re.compile(r"bánh\s+số\s+[123]", re.IGNORECASE)

_CASHIER_SIGNS = (
    "thu ngân",
    "khay ví",
    "sổ giao dịch",
    "đặt cọc",
    "thanh toán cọc",
    "tài khoản nhận",
    "biên lai",
    "nguồn ví",
    "mã tem",
)
_CHAMBER_SIGNS = (
    "khí áp",
    "quy chế",
    "bao gói",
    "ngăn tủ",
    "hồ sơ ấn bản",
    "hồ sơ vật phẩm",
    "tủ kính",
    "trạm điều khiển",
)
_CATALOG_SIGNS = (
    "hộp khoá",
    "hộp khóa",
    "bánh số",
    "ngăn thẻ",
    "tờ dặn",
    "giá trưng bày",
    "đèn bàn",
    "mở chốt",
)
_LOBBY_SIGNS = (
    "kiểm thẻ",
    "đăng nhập",
)


def _is_door_button(ref: dict[str, Any]) -> bool:
    if ref.get("role") != "button":
        return False
    name = str(ref.get("name") or "").strip()
    return bool(_DOOR_NAME_RE.search(name))


def _detect_context_id(refs: list[dict[str, Any]], has_otp: bool, has_visual_shelf: bool) -> str | None:
    """Nhận diện khối `SKILL.md` thuần từ phần tử KHÔNG phải nút cửa (tránh đọc nhầm tên phòng kế tiếp trên cửa)."""
    if has_otp:
        return "thu_ngan"
    if has_visual_shelf:
        return "muc_luc"

    active_refs = [r for r in refs if not _is_door_button(r)]
    ref_blob = " ".join(
        f"{r.get('name', '')} {r.get('region', '')}"
        for r in active_refs
    ).casefold()

    if any(r.get("input_type") == "password" for r in active_refs) or any(k in ref_blob for k in _LOBBY_SIGNS):
        return "tien_sanh"
    if any(k in ref_blob for k in _CATALOG_SIGNS):
        return "muc_luc"
    if any(k in ref_blob for k in _CHAMBER_SIGNS):
        return "khi_ap"
    if any(k in ref_blob for k in _CASHIER_SIGNS):
        return "thu_ngan"
    return None


def _needs_visual_decision(refs: list[dict[str, Any]]) -> bool:
    """True khi trang hiện lưới >= 4 phần tử `role='img'` không bị tấm cận cảnh che phủ."""
    if any(str(r.get("name") or "").startswith("Cất lại:") for r in refs):
        return False
    return sum(1 for r in refs if r.get("role") == "img") >= 4


def _has_duplicate_buttons(refs: list[dict[str, Any]]) -> bool:
    counts = Counter(
        (str(r.get("role") or ""), str(r.get("name") or "").strip())
        for r in refs
        if r.get("role") == "button" and str(r.get("name") or "").strip()
    )
    return any(c >= 2 for c in counts.values())


def _stagnation_metrics(ctx: StepContext) -> tuple[int, int]:
    """Đo dấu hiệu lặp thao tác từ `tried_actions_log` (không dùng screen_index/step_index): `(max_fp_repeats, non_wheel_in_tail)`."""
    mem = ctx.get("memory")
    if not isinstance(mem, Mapping):
        return 0, 0
    prog = mem.get("progress_log")
    tried = prog.get("tried_actions_log") if isinstance(prog, Mapping) else mem.get("tried_actions_log")
    if not isinstance(tried, list) or not tried:
        return 0, 0

    last_room = str(tried[-1].get("room") or "") if isinstance(tried[-1], Mapping) else ""
    recent_non_wheel: list[str] = []
    for entry in reversed(tried):
        if not isinstance(entry, Mapping):
            continue
        if last_room and str(entry.get("room") or "") != last_room:
            break
        name = str(entry.get("name") or "")
        if _WHEEL_NAME_RE.search(name):
            continue
        fp = str(entry.get("fingerprint") or name)
        recent_non_wheel.append(fp)

    window = recent_non_wheel[:14]
    max_rep = max(Counter(window).values(), default=0)
    return max_rep, len(recent_non_wheel)


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Định tuyến theo thao tác, rủi ro biểu mẫu và mức độ lặp trong phòng."""
    refs = list(snapshot.get("refs") or [])
    has_alert = bool(snapshot.get("alerts"))
    has_aria_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_otp_input = any(str(r.get("autocomplete") or "").strip().lower() == "one-time-code" for r in refs)
    has_visual_shelf = _needs_visual_decision(refs)
    has_dup_buttons = _has_duplicate_buttons(refs)
    has_form_inputs = any(r.get("role") in ("textbox", "combobox", "checkbox") for r in refs)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    submit_count = int(ctx.get("submit_count") or 0)
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    max_rep, room_steps = _stagnation_metrics(ctx)

    context_id = _detect_context_id(refs, has_otp_input, has_visual_shelf)
    cheap_model = cheapest_chat_model()

    # 1. Kệ nhiều ảnh -> bật công cụ thị giác gemini-decision-1
    if has_visual_shelf:
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "đối chiếu kệ ảnh bằng công cụ thị giác gemini-decision-1",
            "reason": "phát hiện lưới >=4 phần tử role=img -> bật use_visual_decision",
        }

    # Đóng cận cảnh thuần đọc, kể cả khi phòng đã có nhiều thao tác.
    has_close = any(r.get("role") == "button" and str(r.get("name") or "").startswith("Cất lại:") for r in refs)
    has_wheel = any("bánh số" in str(r.get("name") or "").casefold() for r in refs if r.get("role") == "button")
    if has_close and not (has_form_inputs or has_alert or has_wheel or has_otp_input):
        return {
            "model": cheap_model,
            "reasoning_effort": "none",
            "max_output_tokens": 512,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đóng cận cảnh vừa đọc bằng nút Cất lại",
            "reason": "cận cảnh chỉ đọc, không có biểu mẫu, cảnh báo hay bánh số",
        }

    # 2. Gỡ kẹt nặng
    if failures >= 4 or max_rep >= 6 or room_steps >= 32:
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "medium",
            "max_output_tokens": 2048,
            "temperature": 0.3,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": None,
            "subgoal": "phá vòng lặp và suy luận lại toàn bộ quy chế phòng",
            "reason": f"gỡ kẹt nặng (failures={failures}, max_rep={max_rep}, room_steps={room_steps}) -> gemini-3.8-flash (medium)",
        }

    # 3. Không coi việc điền lại biểu mẫu có aria-invalid là lặp bất thường.
    if (
        failures >= 2 or upgrade_requested or max_rep >= 4
        or (has_alert and max_rep >= 3 and not has_aria_invalid)
        or room_steps >= 20
    ):
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "low",
            "max_output_tokens": 1536,
            "temperature": 0.2,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": None,
            "subgoal": "phân tích lại điều kiện phòng và thoát vòng lặp",
            "reason": f"nâng bậc (failures={failures}, max_rep={max_rep}, room_steps={room_steps}) -> gemini-3.8-flash (low)",
        }

    # 4. Đóng hộp thoại đơn giản -> model rẻ nhất
    if has_dialog and not has_form_inputs and not has_otp_input:
        return {
            "model": cheap_model,
            "reasoning_effort": "none",
            "max_output_tokens": 1024,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đóng hộp thoại thông báo",
            "reason": "hộp thoại modal đơn giản -> model rẻ nhất",
        }

    # 5. Bước nhạy cảm / nhiều ràng buộc (OTP, cảnh báo, nút trùng tên, quy chế khí áp, biểu mẫu thu ngân, đề ẩn đổi tên)
    if (
        has_otp_input
        or has_alert
        or has_aria_invalid
        or has_dup_buttons
        or context_id in ("khi_ap", None)
        or (context_id == "thu_ngan" and (has_form_inputs or submit_count >= 1))
    ):
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "suy luận chính xác theo quy chế / biểu mẫu / cảnh báo an toàn",
            "reason": "bước nhiều ràng buộc hoặc rủi ro cao -> gemini-3.5-flash-lite (low)",
        }

    # 6. Phòng mục lục / biểu mẫu đăng nhập fallback -> gemini-3.1-flash-lite (low)
    if has_form_inputs or context_id in ("tien_sanh", "muc_luc"):
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "điền biểu mẫu theo nhãn ngữ nghĩa hoặc giải chuỗi manh mối phòng",
            "reason": "chuỗi thao tác nhiều bước -> gemini-3.1-flash-lite (low)",
        }

    # 7. Mở đồ vật / đóng cận cảnh cơ bản -> model rẻ nhất
    return {
        "model": cheap_model,
        "reasoning_effort": "none",
        "max_output_tokens": 1024,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "quan sát và điều hướng cơ bản",
        "reason": "thao tác đọc nhãn/mở đồ vật đơn giản -> model rẻ nhất",
    }
