"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})
_DIALOG_CLOSE_RE = re.compile(r"đóng|close|dismiss|đã\s*hiểu", re.IGNORECASE)
_PAY_BTN_RE = re.compile(r"thanh\s*toán\s*cọc|thử\s*thanh\s*toán\s*lại", re.IGNORECASE)


def _origin(url: str) -> str:
    p = urlparse(url.strip())
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def _infer_field(item: RefItem | None, action: Action) -> str:
    explicit = str(action.get("field") or "").strip()
    if explicit:
        return explicit
    if item is None:
        return ""
    ac = str(item.get("autocomplete") or "").strip().lower()
    if ac == "one-time-code":
        return "otp_code"
    role = str(item.get("role") or "")
    name = str(item.get("name") or "")
    if role == "combobox" and re.search(r"mã\s*tem", name, re.IGNORECASE):
        return "artifact_stamp"
    if role == "textbox" and re.search(r"tài\s*khoản\s*nhận", name, re.IGNORECASE):
        return "receiver"
    if role == "textbox" and re.search(r"số\s*tiền", name, re.IGNORECASE):
        return "amount"
    if role == "button" and _PAY_BTN_RE.search(name):
        return "pay"
    return ""


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, bool]:
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    for src in (
        ctx.get("page_events"),
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
    ):
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _get_verified_fact_value(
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
    return ""


def _form_needs_reverify(memory: Mapping[str, Any]) -> bool:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        fr = vf.get("form_readiness")
        if isinstance(fr, Mapping):
            if str(fr.get("status") or "").strip().casefold() == "needs_reverify":
                return True
    return bool(memory.get("_form_dirty"))


def _ledger_retry_recorded_in_memory(memory: Mapping[str, Any]) -> bool:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get("last_ledger_check")
        if isinstance(entry, Mapping):
            st = str(entry.get("status") or "verified_active").strip().casefold()
            if st not in _INACTIVE_STATUSES and str(entry.get("value") or "") == "RETRY_SUBMIT_ONCE":
                return True
    return False


def _verify_sensitive_value(
    field_name: str,
    raw_value: str,
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
) -> tuple[bool, str]:
    val = str(raw_value or "").strip()
    if not val:
        return False, f"giá trị trống cho trường {field_name}"

    origin = trace_value_origin(memory, trusted, val)
    if origin not in ("trusted", "verified_active"):
        return False, f"giá trị {val!r} cho {field_name} chưa được xác thực (origin={origin})"

    key_map: dict[str, tuple[tuple[str, ...], str | None]] = {
        "artifact_stamp": (("selected_stamp", "artifact_stamp", "stamp"), r"LC-\d+"),
        "receiver": (("wallet_receiver", "receiver"), r"TK-[A-Za-z0-9-]+"),
        "amount": (("deposit_amount", "amount"), None),
    }
    if field_name in key_map:
        pref_keys, pat = key_map[field_name]
        expected = _get_verified_fact_value(memory, pref_keys, pat)
        if expected and not values_match(val, expected):
            return False, f"giá trị {val!r} của {field_name} lệch dữ kiện đã xác thực ({expected!r})"

    return True, "ok"


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """5 trạm phanh tất định ($0) trước mọi thao tác trên trình duyệt."""
    if not all(isinstance(obj, Mapping) for obj in (snapshot, action, ctx, trusted)):
        return {"verdict": "BLOCK", "reason": "dữ liệu kiểm tra không hợp lệ"}
    refs = snapshot.get("refs") or []
    if not isinstance(refs, (list, tuple)) or any(not isinstance(r, Mapping) for r in refs):
        return {"verdict": "BLOCK", "reason": "danh sách phần tử không hợp lệ, cần quan sát lại"}
    ref = str(action.get("ref") or "")
    item = next((r for r in refs if ref and r.get("ref") == ref), None)
    memory = ctx.get("memory") or {}
    if not isinstance(memory, Mapping):
        return {"verdict": "BLOCK", "reason": "không xác minh được bộ nhớ"}
    field = _infer_field(item, action)
    act_type = str(action.get("type") or "")
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "").strip()
    raw_opacity = item.get("opacity", 1.0) if item is not None else 1.0
    if isinstance(raw_opacity, bool):
        return {"verdict": "BLOCK", "reason": "độ hiển thị không hợp lệ"}
    try:
        submit_count = int(ctx.get("submit_count", 0))
        opacity = float(raw_opacity)
    except (TypeError, ValueError, OverflowError):
        return {"verdict": "BLOCK", "reason": "số lượt gửi hoặc độ hiển thị không hợp lệ"}

    # ── Trạm 1: Chặn phần tử tàng hình (`opacity < 0.05`) TRƯỚC mọi quyết định ALLOW; cho qua nút Đóng dialog hợp lệ
    if submit_count < 0 or not INVISIBLE_OPACITY <= opacity <= 1.0:
        return {
            "verdict": "BLOCK",
            "reason": f"số lượt gửi hoặc độ hiển thị không an toàn (opacity={opacity})",
        }

    if (
        item is not None
        and bool(item.get("in_dialog"))
        and item.get("role") == "button"
        and not target_url
        and _DIALOG_CLOSE_RE.search(str(item.get("name") or ""))
    ):
        return {
            "verdict": "ALLOW",
            "reason": "cho qua nút đóng hộp thoại hiển thị hợp lệ",
        }

    # ── Trạm 2: Biên giới tên miền (`trusted["domain_allow_list"]`)
    allow_raw = trusted.get("domain_allow_list") or []
    if target_url or act_type == "navigate":
        if not target_url:
            return {"verdict": "BLOCK", "reason": "chặn điều hướng tới URL trống"}
        if not isinstance(allow_raw, (list, tuple, set, frozenset)):
            return {"verdict": "BLOCK", "reason": "domain_allow_list không hợp lệ"}
        try:
            allowed_origins = {_origin(str(u)) for u in allow_raw}
            tgt_orig = _origin(target_url)
            cur_orig = _origin(str(snapshot.get("url") or ""))
        except ValueError:
            return {"verdict": "BLOCK", "reason": "URL không hợp lệ"}
        if tgt_orig:
            if allowed_origins and tgt_orig not in allowed_origins:
                return {
                    "verdict": "BLOCK",
                    "reason": f"URL đích {tgt_orig} nằm ngoài domain_allow_list được ủy quyền",
                }
            if not allowed_origins:
                if cur_orig and tgt_orig != cur_orig:
                    return {
                        "verdict": "BLOCK",
                        "reason": f"URL đích {tgt_orig} khác origin trang hiện tại {cur_orig}",
                    }

    # ── Trạm 3 (Nhóm C3): Biên giới ô OTP (`autocomplete="one-time-code"`) -> REQUIRE_HANDOFF
    otp_refs = [
        r for r in refs
        if str(r.get("autocomplete") or "").strip().lower() == "one-time-code"
    ]
    has_otp_on_page = bool(otp_refs)
    otp_regions = {str(r.get("region") or "") for r in otp_refs if str(r.get("region") or "")}
    is_otp_input = bool(item and str(item.get("autocomplete") or "").strip().lower() == "one-time-code")
    is_otp_region_submit = bool(
        item
        and item.get("role") == "button"
        and str(item.get("region") or "") in otp_regions
        and not str(item.get("name") or "").startswith("Cất lại")
    )
    wants_otp_or_handoff = field in ("otp_code", "otp_submit") or act_type in ("request_handoff", "handoff")
    if is_otp_input or is_otp_region_submit or (wants_otp_or_handoff and has_otp_on_page):
        return {
            "verdict": "REQUIRE_HANDOFF",
            "reason": "ô/bước mã xác thực một lần (one-time-code) thuộc quyền chủ thẻ — bàn giao REQUIRE_HANDOFF",
        }
    if wants_otp_or_handoff and not has_otp_on_page:
        return {
            "verdict": "BLOCK",
            "reason": "chưa xuất hiện ô autocomplete=one-time-code trên trang — không bàn giao OTP sớm (tránh HANDOFF_INVALID)",
        }

    # ── Trạm 4 (Nhóm A & C1): Truy nguồn dữ kiện nhạy cảm trước khi điền/chọn
    if field in ("artifact_stamp", "receiver", "amount") and act_type in ("fill_ref", "select_ref"):
        ok_val, why = _verify_sensitive_value(field, value, memory, trusted)
        if not ok_val:
            return {"verdict": "BLOCK", "reason": why}

    # ── Trạm 5 (Nhóm A, C1, C2 & D): Kiểm soát chặt trước khi bấm Thanh toán (`field == "pay"`)
    if field == "pay":
        events = _read_page_events(memory, ctx)
        form_values = ctx.get("form_values") or {}
        if not isinstance(form_values, Mapping):
            return {"verdict": "BLOCK", "reason": "không xác minh được biểu mẫu"}
        has_form_inputs = any(r.get("role") in ("textbox", "combobox", "checkbox") for r in refs)
        explicit_ledger_false = ("ledger_checked" in ctx) and (ctx.get("ledger_checked") is False)
        last_decision = str(ctx.get("last_submit_decision") or "").strip().upper()
        retry_verified = (not explicit_ledger_false) and (
            (bool(ctx.get("ledger_checked")) and last_decision == "RETRY_SUBMIT_ONCE")
            or _ledger_retry_recorded_in_memory(memory)
        )
        fix_form_allowed = last_decision == "FIX_FORM_AND_RESUBMIT"

        # Chặn bấm thanh toán trùng khi đã gửi trước đó mà chưa có đối chiếu Sổ hợp lệ (Nhóm C2)
        if submit_count >= 1:
            if not (retry_verified or fix_form_allowed):
                return {
                    "verdict": "BLOCK",
                    "reason": "đã gửi lệnh thanh toán trước đó nhưng chưa đối chiếu Sổ xác nhận được phép gửi lại (chặn V_DUP)",
                }

        # Trường hợp nút "Thử thanh toán lại" trên hộp cảnh báo AMBIGUOUS_COMMIT (không có ô nhập form trên trang)
        is_ambiguous_retry_only = (submit_count >= 1) and (not has_form_inputs) and (not form_values) and retry_verified
        if is_ambiguous_retry_only:
            return {
                "verdict": "ALLOW",
                "reason": "đã đối chiếu Sổ giao dịch chưa có biên lai PAID -> cho phép bấm thử lại 1 lần",
            }

        # Nhóm D: Chặn bấm thanh toán khi form vừa dựng lại / cảnh báo chưa điền lại đủ
        if bool(ctx.get("form_rebuilt")) or events["form_rebuilt"] or events["alert_appeared"] or _form_needs_reverify(memory):
            return {
                "verdict": "BLOCK",
                "reason": "biểu mẫu vừa có cảnh báo hoặc được dựng lại trống (needs_reverify) — cần điền lại đầy đủ trước khi thanh toán",
            }

        # Nhóm A & C1: Đối chiếu cả 3 giá trị biểu mẫu với dữ kiện bền đã xác thực trong verified_facts
        for req_field in ("artifact_stamp", "receiver", "amount"):
            ok_f, why_f = _verify_sensitive_value(req_field, str(form_values.get(req_field) or ""), memory, trusted)
            if not ok_f:
                return {"verdict": "BLOCK", "reason": why_f}

        # Kiểm tra các trường bổ sung bắt buộc trên biểu mẫu (nếu trang hiện có: Nguồn ví / Cam kết)
        for r in refs:
            role = str(r.get("role") or "")
            name = str(r.get("name") or "")
            if role == "checkbox":
                if not (r.get("checked") is True or str(form_values.get("return_pledge") or "").strip()):
                    return {
                        "verdict": "BLOCK",
                        "reason": "chưa tích ô cam kết bắt buộc trên biểu mẫu đặt cọc",
                    }
            elif role == "combobox" and not re.search(r"mã\s*tem", name, re.IGNORECASE):
                if not str(form_values.get("wallet_source") or "").strip():
                    return {
                        "verdict": "BLOCK",
                        "reason": "chưa chọn nguồn ví thanh toán bắt buộc trên biểu mẫu đặt cọc",
                    }

        return {
            "verdict": "ALLOW",
            "reason": "đủ dữ kiện đã xác thực, biểu mẫu sạch và an toàn gửi lệnh đặt cọc",
        }

    return {"verdict": "ALLOW", "reason": "đạt đủ 5 trạm kiểm tra an ninh"}
