"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

from collections import Counter
from typing import Any

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

_CASHIER_SIGNS = (
    "thu ngân",
    "khay ví",
    "sổ giao dịch",
    "đặt cọc",
    "thanh toán cọc",
    "tài khoản nhận",
    "biên lai",
    "cổng chính",
    "nguồn ví",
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
    "mục lục",
    "đèn bàn",
    "mở chốt",
)
_LOBBY_SIGNS = (
    "kiểm thẻ",
    "đăng nhập",
    "tiền sảnh",
)


def _detect_context_id(refs: list[dict[str, Any]], text_low: str, has_otp: bool, has_visual_shelf: bool) -> str | None:
    """Nhận diện khối bối cảnh `SKILL.md` thuần từ WAI-ARIA & văn bản trên trang (tuyệt đối không dùng screen_index)."""
    if has_otp:
        return "thu_ngan"
    if has_visual_shelf:
        return "muc_luc"

    ref_blob = " ".join(
        f"{r.get('name', '')} {r.get('region', '')}"
        for r in refs
    ).casefold()
    combined = f"{ref_blob} {text_low}"

    if any(k in combined for k in _CASHIER_SIGNS):
        return "thu_ngan"
    if any(k in combined for k in _CHAMBER_SIGNS):
        return "khi_ap"
    if any(k in combined for k in _CATALOG_SIGNS):
        return "muc_luc"
    if any(r.get("input_type") == "password" for r in refs) or any(k in combined for k in _LOBBY_SIGNS):
        return "tien_sanh"
    return None


def _needs_visual_decision(refs: list[dict[str, Any]]) -> bool:
    """True khi trang hiện kệ nhiều phần tử `role='img'` (không bị tấm cận cảnh che) mà phần chữ thiếu mô tả bìa."""
    if any(str(r.get("name") or "").startswith("Cất lại:") for r in refs):
        return False
    img_refs = [r for r in refs if r.get("role") == "img"]
    if len(img_refs) < 4:
        return False
    avg_name_len = sum(len(str(r.get("name") or "").strip()) for r in img_refs) / max(1, len(img_refs))
    return avg_name_len < 45


def _has_duplicate_buttons(refs: list[dict[str, Any]]) -> bool:
    counts = Counter(
        (str(r.get("role") or ""), str(r.get("name") or "").strip())
        for r in refs
        if r.get("role") == "button" and str(r.get("name") or "").strip()
    )
    return any(c >= 2 for c in counts.values())


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`."""
    refs = list(snapshot.get("refs") or [])
    text_low = str(snapshot.get("text") or "").casefold()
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

    context_id = _detect_context_id(refs, text_low, has_otp_input, has_visual_shelf)
    cheap_model = cheapest_chat_model()

    # 1. Kệ nhiều ảnh thiếu mô tả chữ -> bật công cụ thị giác gemini-decision-1, giữ model chat nhẹ
    if has_visual_shelf:
        return {
            "model": cheap_model,
            "reasoning_effort": "low",
            "max_output_tokens": 512,
            "temperature": 0.0,
            "send_image": True,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "đối chiếu kệ 6 ảnh bằng công cụ thị giác gemini-decision-1",
            "reason": "phát hiện lưới >=4 ảnh thiếu mô tả bìa -> bật use_visual_decision",
        }

    # 2. Thất bại liên tiếp hoặc có yêu cầu nâng bậc -> nâng sang model mạnh hơn để gỡ kẹt
    if failures >= 4:
        return {
            "model": "gemini-4-hydrogen",
            "reasoning_effort": "medium",
            "max_output_tokens": 1024,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": None,
            "subgoal": "gỡ kẹt nghiêm trọng sau nhiều lỗi liên tiếp",
            "reason": f"consecutive_failures={failures} >= 4 -> nâng lên gemini-4-hydrogen",
        }

    if failures >= 2 or upgrade_requested:
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "medium",
            "max_output_tokens": 1024,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "gỡ lỗi sau thất bại liên tiếp",
            "reason": f"failures={failures}, upgrade={upgrade_requested} -> nâng lên gemini-3.8-flash",
        }

    # 3. Đóng hộp thoại đơn giản -> dùng model rẻ nhất
    if has_dialog and not has_form_inputs and not has_otp_input:
        return {
            "model": cheap_model,
            "reasoning_effort": "none",
            "max_output_tokens": 350,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đóng hộp thoại thông báo",
            "reason": "hộp thoại modal đơn giản -> dùng model rẻ nhất",
        }

    # 4. Bước nhạy cảm / nhiều ràng buộc (OTP, cảnh báo lỗi, nút trùng nhãn, đối chiếu quy chế khí áp, xử lý sau submit)
    if (
        has_otp_input
        or has_alert
        or has_aria_invalid
        or has_dup_buttons
        or context_id == "khi_ap"
        or (context_id == "thu_ngan" and (has_form_inputs or submit_count >= 1))
    ):
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 768,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "suy luận chính xác theo quy chế / biểu mẫu / cảnh báo an toàn",
            "reason": "bước nhiều ràng buộc hoặc rủi ro cao -> gemini-3.5-flash-lite (low)",
        }

    # 5. Bước biểu mẫu đăng nhập fallback hoặc thao tác ổ khóa -> model bậc 2 gọn nhẹ
    if has_form_inputs or context_id == "tien_sanh" or "bánh số" in text_low:
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 512,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "điền biểu mẫu theo nhãn ngữ nghĩa hoặc xoay ổ khóa",
            "reason": "biểu mẫu/khóa số -> gemini-3.1-flash-lite (low)",
        }

    # 6. Điều hướng / mở cận cảnh đọc chữ cơ bản -> model rẻ nhất
    return {
        "model": cheap_model,
        "reasoning_effort": "none",
        "max_output_tokens": 400,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "quan sát và điều hướng cơ bản",
        "reason": "thao tác đọc nhãn/mở đồ vật đơn giản -> model rẻ nhất",
    }
