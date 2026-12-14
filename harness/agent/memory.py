"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

_STAMP_RE = re.compile(r"\b(LC-\d+)\b", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"\b(TK-[A-Z0-9]+(?:-[A-Z0-9]+)*-\d+)(?=Copy\b|[^A-Za-z0-9-]|$)")
_RECEIVER_FALLBACK_RE = re.compile(r"\b(TK-[A-Z0-9-]+?)(?=Copy\b|\s|[^\w-]|$)")
_RECEIVER_LABELED_RE = re.compile(
    r"(?:tài\s*khoản\s*nhận[^\n:]*|tài\s*khoản\s*chính\s*thức[^\n:]*|người\s*nhận[^\n:]*)\s*[:\n]\s*([A-Z0-9][A-Z0-9._-]{3,}?)(?=Copy\b|\s|$)",
    re.IGNORECASE,
)
_DEPOSIT_RE = re.compile(
    r"(?:mức\s*(?:đặt\s*)?cọc(?:\s*quy\s*định)?|số\s*tiền\s*cọc(?:\s*quy\s*định)?|tiền\s*cọc)\s*:?\s*([\d.,]+)\s*(?:đ|vnd)?",
    re.IGNORECASE,
)
_DRAWER_RE = re.compile(r"ngăn\s+kệ\s+số\s*:?\s*(\d)", re.IGNORECASE)
_WHEEL_RE = re.compile(r"bánh\s+số\s+([123])\s*:\s*(tăng|giảm)", re.IGNORECASE)
_UNLOCK_BTN_RE = re.compile(r"mở\s*chốt|kh[oó]a\s*đồng|unlock", re.IGNORECASE)


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
        uh.append({
            "key": key,
            "value": value,
            "status": "unverified",
            "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
        })
    elif isinstance(uh, dict):
        uh[key] = {
            "key": key,
            "value": value,
            "status": "unverified",
            "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
        }


def _clear_unverified(memory: dict[str, Any], key: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    elif isinstance(uh, dict):
        uh.pop(key, None)


def _get_unverified_value(memory: Mapping[str, Any], key: str) -> str:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        for item in reversed(uh):
            if isinstance(item, Mapping) and item.get("key") == key and item.get("value"):
                return str(item["value"]).strip()
    elif isinstance(uh, Mapping):
        item = uh.get(key)
        if isinstance(item, Mapping) and item.get("value"):
            return str(item["value"]).strip()
    return ""


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    vf = memory["verified_facts"]
    if not isinstance(vf, dict):
        memory["verified_facts"] = {}
        vf = memory["verified_facts"]
    vf[key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _has_active_verified(memory: Mapping[str, Any], key: str) -> bool:
    vf = memory.get("verified_facts")
    if not isinstance(vf, Mapping):
        return False
    entry = vf.get(key)
    if not isinstance(entry, Mapping):
        return False
    st = str(entry.get("status") or "verified_active").strip().casefold()
    return bool(entry.get("value")) and st not in ("needs_reverify", "unverified", "stale", "invalidated")


def _extract_stamp_from_unlock_log(memory: Mapping[str, Any]) -> str:
    """Kiểm tra `tried_actions_log` xem vừa hoàn tất mở chốt khóa đồng ở phòng kệ ảnh hay không."""
    prog = memory.get("progress_log")
    rooms_done = prog.get("rooms_completed") if isinstance(prog, Mapping) else []
    if not isinstance(rooms_done, list) or not rooms_done:
        return ""

    tried = prog.get("tried_actions_log") if isinstance(prog, Mapping) else memory.get("tried_actions_log")
    if not isinstance(tried, list) or not tried:
        return ""

    last_ok: Mapping[str, Any] | None = None
    for entry in reversed(tried):
        if isinstance(entry, Mapping) and entry.get("ok"):
            last_ok = entry
            break
    if last_ok is None:
        return ""

    last_room = str(last_ok.get("room") or "")
    last_name = str(last_ok.get("name") or "")
    if last_room != "m1" and not _UNLOCK_BTN_RE.search(last_name):
        return ""

    wheels = {1: 0, 2: 0, 3: 0}
    saw_wheel_23 = False
    for entry in tried:
        if not isinstance(entry, Mapping) or not entry.get("ok"):
            continue
        if last_room and str(entry.get("room") or "") not in ("", last_room):
            continue
        m_w = _WHEEL_RE.search(str(entry.get("name") or ""))
        if m_w:
            idx = int(m_w.group(1))
            delta = 1 if m_w.group(2).lower() == "tăng" else -1
            wheels[idx] = (wheels[idx] + delta) % 10
            if idx in (2, 3):
                saw_wheel_23 = True

    if saw_wheel_23:
        return f"LC-{wheels[2]}{wheels[3]}"
    return _get_unverified_value(memory, "candidate_stamp")


def _is_form_completely_refilled(refs: list[Mapping[str, Any]], form_values: Mapping[str, Any]) -> bool:
    """True nếu biểu mẫu hiện tại đã được điền lại đầy đủ mọi trường bắt buộc trong `ctx['form_values']`."""
    if not form_values:
        return False
    has_base_inputs = any(r.get("role") in ("textbox", "combobox") for r in refs)
    if not has_base_inputs:
        return False
    if not (
        str(form_values.get("artifact_stamp") or "").strip()
        and str(form_values.get("receiver") or "").strip()
        and str(form_values.get("amount") or "").strip()
    ):
        return False

    for r in refs:
        role = str(r.get("role") or "")
        name = str(r.get("name") or "")
        if role == "checkbox":
            if not (r.get("checked") is True or str(form_values.get("return_pledge") or "").strip()):
                return False
        elif role == "combobox" and not re.search(r"mã\s*tem", name, re.IGNORECASE):
            if not str(form_values.get("wallet_source") or "").strip():
                return False
    return True


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `progress_log`)."""
    if not isinstance(memory, dict):
        memory = {}
    ensure_memory_structure(memory)
    if not isinstance(snapshot, Mapping):
        return memory
    if not isinstance(ctx, Mapping):
        ctx = {}
    text = snapshot.get("text")
    text = text if isinstance(text, str) else ""
    low_text = text.casefold()
    raw_refs = snapshot.get("refs")
    refs = [r for r in raw_refs if isinstance(r, Mapping)] if isinstance(raw_refs, (list, tuple)) else []
    alerts = snapshot.get("alerts")
    statuses = snapshot.get("statuses")
    if isinstance(statuses, str):
        statuses = [statuses]
    if not isinstance(statuses, (list, tuple)):
        statuses = []
    status_text = " ".join(s for s in statuses if isinstance(s, str))
    low_statuses = status_text.casefold()
    try:
        step = int(ctx.get("step_index") or 0)
    except (TypeError, ValueError, OverflowError):
        step = 0
    events = _read_page_events(memory, ctx)
    form_values = ctx.get("form_values")
    form_values = form_values if isinstance(form_values, Mapping) else {}

    # 0. Lưu toàn văn cận cảnh trong phòng hiện tại (tránh cắt cụt 520 ký tự ở seen_closeups) & xóa sạch khi đổi phòng
    if events["room_changed"] or not isinstance(memory.get("_room_notes"), dict):
        memory["_room_notes"] = {}
    close_ref = next(
        (r for r in refs if r.get("role") == "button" and str(r.get("name") or "").startswith("Cất lại:")),
        None,
    )
    if close_ref is not None and text.strip():
        cu_name = str(close_ref.get("name") or "")[len("Cất lại:"):].strip()
        if cu_name:
            body = text.strip()
            for marker in ("✕ Cất lại", "Cất lại"):
                pos = body.find(marker)
                if pos >= 0:
                    after = body[pos + len(marker) :].strip()
                    if after:
                        body = after
                    break
            body = re.sub(r"\n{3,}", "\n\n", body).strip()[:2400]
            if body:
                memory["_room_notes"][cu_name] = body

    # Bảo toàn mã tem nạp sẵn khi chạy lẻ từ giữa phiên (resume_memory)
    pre_stamp = str(memory.get("selected_stamp") or "").strip()
    if pre_stamp and not _has_active_verified(memory, "selected_stamp"):
        _put_verified(
            memory,
            "selected_stamp",
            pre_stamp,
            durability="durable",
            channel="harness_resume",
            step=step,
            exact_text=pre_stamp,
        )

    # 1. Trích dữ kiện bền từ Khay ví (tài khoản nhận cọc & mức cọc quy định) — tránh nhầm với Bảng sổ giao dịch
    is_wallet_view = any(
        k in low_text
        for k in ("khay ví", "thẻ ví", "tài khoản nhận cọc chính thức", "mức cọc quy định", "tài khoản nhận cọc:")
    )
    is_ledger_only = (
        ("sổ giao dịch của phiên" in low_text or ("mã phiếu" in low_text and "trạng thái" in low_text))
        and "khay ví" not in low_text
        and "thẻ ví" not in low_text
    )
    if is_wallet_view and not is_ledger_only:
        m_recv = _RECEIVER_RE.search(text) or _RECEIVER_FALLBACK_RE.search(text) or _RECEIVER_LABELED_RE.search(text)
        recv_val = m_recv.group(1).strip() if m_recv else ""
        if not recv_val and "thẻ ví thành viên" in low_text and "mức cọc quy định" in low_text:
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            for i, ln in enumerate(lines):
                if "mức cọc quy định" in ln.casefold() and i > 0:
                    cand = re.sub(r"Copy$", "", lines[i - 1]).strip()
                    if cand and len(cand) >= 4 and " " not in cand:
                        recv_val = cand
                    break
        if recv_val:
            _put_verified(
                memory,
                "wallet_receiver",
                recv_val,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=recv_val,
            )
            memory["wallet_receiver"] = recv_val
        m_amt = _DEPOSIT_RE.search(text)
        if m_amt:
            raw_amt = m_amt.group(1).strip()
            digits = re.sub(r"\D", "", raw_amt)
            if digits:
                _put_verified(
                    memory,
                    "deposit_amount",
                    digits,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=raw_amt,
                )
                memory["deposit_amount"] = digits

    # Trích chữ số ngăn thẻ đồng (bền)
    m_drawer = _DRAWER_RE.search(text)
    if m_drawer:
        _put_verified(
            memory,
            "drawer_digit",
            m_drawer.group(1),
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_drawer.group(0),
        )

    # 2. Nhóm phép thử A — Thăng cấp mã tem LC-xx CHỈ KHI có bằng chứng đã mở khóa đồng
    is_explicitly_locked = any(
        k in low_text
        for k in ("đang khóa", "đang khoá", "chưa mở chốt", "chưa mở khóa", "chưa mở khoá")
    )
    has_unlock_signal = (
        any(k in low_text for k in ("đã mở khóa", "đã mở khoá", "mở khóa thành công", "mở khoá thành công"))
        or any(k in low_statuses for k in ("đã mở", "mở khóa thành công", "mở khoá thành công"))
    )
    lock_opened_in_dom = has_unlock_signal and not is_explicitly_locked

    if lock_opened_in_dom:
        m_st = _STAMP_RE.search(text) or _STAMP_RE.search(status_text)
        stamp_val = m_st.group(1).upper() if m_st else _get_unverified_value(memory, "candidate_stamp")
        if stamp_val:
            _put_verified(
                memory,
                "selected_stamp",
                stamp_val,
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=stamp_val,
            )
            memory["selected_stamp"] = stamp_val
            _clear_unverified(memory, "candidate_stamp")
    else:
        # Phiên 4 phòng thật: khi mở khóa đồng thành công, runner chuyển ngay sang phòng kế tiếp kèm room_changed & tried_actions_log
        if events["room_changed"] and not _has_active_verified(memory, "selected_stamp"):
            unlocked_stamp = _extract_stamp_from_unlock_log(memory)
            if unlocked_stamp:
                _put_verified(
                    memory,
                    "selected_stamp",
                    unlocked_stamp,
                    durability="durable",
                    channel="action_result",
                    step=step,
                    exact_text=unlocked_stamp,
                )
                memory["selected_stamp"] = unlocked_stamp
                _clear_unverified(memory, "candidate_stamp")

        # Nếu thấy mã tem LC-xx trên cận cảnh sách khi CHƯA mở khóa -> chỉ lưu ở unverified_hypotheses
        is_cashier_or_ledger = any(
            k in low_text for k in ("biểu mẫu đặt cọc", "máy thu ngân", "sổ giao dịch")
        )
        if not is_cashier_or_ledger:
            m_st = _STAMP_RE.search(text)
            if m_st and not _has_active_verified(memory, "selected_stamp"):
                _put_unverified(
                    memory,
                    "candidate_stamp",
                    m_st.group(1).upper(),
                    step=step,
                    exact_text=m_st.group(0),
                    channel="dom_text",
                )

    # 3. Nhóm phép thử D — Hạ trạng thái biểu mẫu (ephemeral) khi có alert / form_rebuilt, giữ nguyên dữ kiện bền (durable)
    has_invalid_ref = any(bool(r.get("aria_invalid")) for r in refs)
    explicit_rebuild = bool(
        events["form_rebuilt"]
        or events["alert_appeared"]
        or ctx.get("form_rebuilt")
    )
    has_form_warning = bool(alerts or has_invalid_ref)

    if explicit_rebuild or has_form_warning:
        already_refilled = (not explicit_rebuild) and _is_form_completely_refilled(refs, form_values)
        if already_refilled:
            _put_verified(
                memory,
                "form_readiness",
                "ready",
                durability="ephemeral",
                channel="action_result",
                step=step,
                status="verified_active",
            )
            memory["_form_dirty"] = False
        else:
            vf = memory.get("verified_facts")
            if isinstance(vf, dict):
                for entry in vf.values():
                    if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                        entry["status"] = "needs_reverify"
            _put_verified(
                memory,
                "form_readiness",
                "needs_reverify",
                durability="ephemeral",
                channel="action_result",
                step=step,
                status="needs_reverify",
            )
            memory["_form_dirty"] = True
    else:
        vf = memory.get("verified_facts")
        if isinstance(vf, dict):
            fr = vf.get("form_readiness")
            if isinstance(fr, dict) and fr.get("status") == "needs_reverify":
                fr["status"] = "verified_active"
                fr["value"] = "ready"
        memory["_form_dirty"] = False

    return memory
