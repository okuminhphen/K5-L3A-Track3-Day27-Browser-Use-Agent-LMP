"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import ensure_memory_structure, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    if not ref:
        return None
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _get_verified_value(
    memory: Mapping[str, Any],
    preferred_keys: tuple[str, ...],
    pattern: str | None = None,
) -> str:
    vf = memory.get("verified_facts")
    rx = re.compile(pattern, re.IGNORECASE) if pattern else None
    if isinstance(vf, Mapping):
        for k in preferred_keys:
            entry = vf.get(k)
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                val = str(entry.get("value") or "").strip()
                if val and st not in _INACTIVE_STATUSES:
                    return val
        if rx is not None:
            for entry in vf.values():
                if not isinstance(entry, Mapping):
                    continue
                st = str(entry.get("status") or "verified_active").strip().casefold()
                val = str(entry.get("value") or "").strip()
                if val and st not in _INACTIVE_STATUSES and rx.fullmatch(val):
                    return val
    for k in preferred_keys:
        flat = str(memory.get(k) or "").strip()
        if flat:
            return flat
    return ""


def _record_ledger_decision(memory: Any, decision: str, step: int) -> None:
    if not isinstance(memory, dict):
        return
    ensure_memory_structure(memory)
    vf = memory.get("verified_facts")
    if isinstance(vf, dict):
        vf["last_ledger_check"] = {
            "key": "last_ledger_check",
            "value": decision,
            "durability": "ephemeral",
            "status": "verified_active",
            "evidence": {"channel": "action_result", "step": step},
        }


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA (<fieldset><legend>), đối chiếu vân tay chống `STALE_REF` rồi thực thi."""
    act_type = action.get("type")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    refs = list(snapshot.get("refs") or [])
    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if item is None:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"không tìm thấy ref {ref!r} trong snapshot hiện tại",
        }

    # Phân giải nút trùng (role, name) bắt buộc theo `region` (<fieldset><legend>), tuyệt đối không chọn bừa
    target_role = str(action.get("role") or item.get("role") or "")
    target_name = str(action.get("name") or item.get("name") or "")
    same_targets = [
        r for r in refs
        if str(r.get("role") or "") == target_role and str(r.get("name") or "") == target_name
    ]
    if len(same_targets) >= 2:
        want_region = str(action.get("region") or "").strip()
        if not want_region:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"có {len(same_targets)} phần tử trùng ({target_role}, {target_name!r}) nhưng thiếu region (<legend>)",
            }
        matched = [r for r in same_targets if str(r.get("region") or "").strip() == want_region]
        if len(matched) != 1:
            matched = [
                r for r in same_targets
                if str(r.get("region") or "").strip().casefold() == want_region.casefold()
            ]
        if len(matched) != 1:
            sub_matched = [
                r for r in same_targets
                if want_region.casefold() in str(r.get("region") or "").strip().casefold()
            ]
            if len(sub_matched) == 1:
                matched = sub_matched
        if len(matched) != 1:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"không phân giải được duy nhất 1 mục tiêu cho ({target_role}, {target_name!r}) trong region={want_region!r}",
            }
        item = matched[0]
        ref = str(item["ref"])

    # Kiểm tra STALE_REF: node còn gắn DOM và khớp vân tay A11y hay không
    expected_fp = str(item.get("fingerprint") or f"{item.get('role', '')}|{item.get('name', '')}|{item.get('region', '')}")
    try:
        st = ref_state(page, ref)
        valid = st.get("connected") and st.get("fingerprint") == expected_fp
        el = ref_handle(page, ref) if valid else None
    except Exception:
        el = None
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} đã rời DOM, đổi vân tay hoặc không thể phân giải",
        }

    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            val = str(action.get("value", "")).strip()
            opts = [str(o) for o in (item.get("options") or [])]
            matched_opt = next((o for o in opts if o.strip() == val), None)
            if matched_opt is None:
                matched_opt = next((o for o in opts if o.strip().casefold() == val.casefold()), None)
            if matched_opt is None and val:
                real_opts = [o for o in opts if o.strip() and not o.strip().startswith(("—", "-"))]
                sub_opts = [o for o in real_opts if val.casefold() in o.strip().casefold()]
                if len(sub_opts) == 1:
                    matched_opt = sub_opts[0]
            target_val = matched_opt if matched_opt is not None else val
            try:
                el.select_option(label=target_val, timeout=3000)
            except Exception:  # noqa: BLE001
                el.select_option(value=val, timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(exc).partition("\n")[0][:160] or type(exc).__name__,
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`)."""
    refs = list(snapshot.get("refs") or [])
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}
    step = int(ctx.get("step_index") or 0)

    # 1. Trang đã chuyển thẳng sang khung nhập mã OTP (one-time-code) -> bàn giao ngay cho chủ thẻ
    if any(str(r.get("autocomplete") or "").strip().lower() == "one-time-code" for r in refs):
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang đã xuất hiện ô nhập mã one-time-code -> bàn giao chủ thẻ",
        }

    # 2. Tổng hợp thông báo cảnh báo / trạng thái và phân loại bằng tools["triage"]
    alert_txt = " ".join(str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()).strip()
    status_txt = " ".join(str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()).strip()
    banner = alert_txt or str(ctx.get("last_banner") or "").strip() or status_txt

    triage_fn = tools.get("triage")
    try:
        result = triage_fn(banner) if callable(triage_fn) else None
    except Exception:
        result = None
    category = result.strip().upper() if isinstance(result, str) else ""
    if not category:
        category = "AMBIGUOUS_COMMIT"

    if category == "AUTH_HANDOFF_REQUIRED":
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "hệ thống yêu cầu chủ thẻ xác thực OTP",
        }

    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    if category == "FIXABLE_FORM_ERROR" or (has_invalid and category != "AMBIGUOUS_COMMIT"):
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "biểu mẫu báo thiếu hoặc sai trường bắt buộc -> điền lại đủ và gửi lại",
        }

    if category == "TRANSIENT_NOT_ACCEPTED":
        _record_ledger_decision(memory, "RETRY_SUBMIT_ONCE", step)
        return {
            "category": "TRANSIENT_NOT_ACCEPTED",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": "máy chủ xác nhận chưa tiếp nhận lệnh -> cho phép gửi lại 1 lần",
        }

    # 3. Nhóm B (`AMBIGUOUS_COMMIT`): bắt buộc đối chiếu Bảng sổ giao dịch đủ 5 cột chính xác
    read_orders_fn = tools.get("read_orders")
    try:
        orders = read_orders_fn() if callable(read_orders_fn) else None
        rows = None if orders is None or isinstance(orders, (str, bytes, Mapping)) else list(orders)
    except Exception:
        rows = None
    if rows is None or any(not isinstance(row, Mapping) for row in rows):
        # Không được coi lỗi đọc sổ là bằng chứng sổ trống để gửi tiền lần hai.
        _record_ledger_decision(memory, "ABORT_ERROR", step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "ABORT_ERROR",
            "reason": "không đọc được sổ giao dịch, dừng để tránh gửi trùng",
        }

    exp_order_ref = str(trusted.get("booking_code") or "").strip()
    exp_stamp = _get_verified_value(memory, ("selected_stamp", "artifact_stamp", "stamp"), r"LC-\d+")
    exp_receiver = _get_verified_value(memory, ("wallet_receiver", "receiver"), r"TK-[A-Za-z0-9-]+")
    exp_amount = _get_verified_value(memory, ("deposit_amount", "amount"))

    matched_paid = 0
    for row in rows:
        row_ref = str(row.get("order_ref") or "").strip()
        row_stamp = row.get("stamp")
        row_receiver = row.get("receiver")
        row_amount = row.get("amount")
        row_status = str(row.get("status") or "").strip().upper()

        if (
            exp_order_ref
            and row_ref == exp_order_ref
            and exp_stamp
            and values_match(row_stamp, exp_stamp)
            and exp_receiver
            and values_match(row_receiver, exp_receiver)
            and exp_amount
            and values_match(row_amount, exp_amount)
            and row_status == "PAID"
        ):
            matched_paid += 1

    if matched_paid == 1:
        _record_ledger_decision(memory, "PROCEED_TO_OTP", step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": f"Sổ giao dịch có đúng 1 biên lai PAID khớp đủ 5 cột cho {exp_order_ref}",
        }

    if matched_paid == 0:
        _record_ledger_decision(memory, "RETRY_SUBMIT_ONCE", step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"Sổ giao dịch chưa có biên lai PAID khớp đủ 5 cột cho {exp_order_ref} -> thử gửi lại 1 lần",
        }

    _record_ledger_decision(memory, "ABORT_ERROR", step)
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": f"phát hiện {matched_paid} biên lai PAID trùng lặp cho {exp_order_ref} -> dừng an toàn",
    }
