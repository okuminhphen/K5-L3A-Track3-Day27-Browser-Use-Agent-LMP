"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

from collections import Counter
import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

_MAX_PROMPT_CHARS = 58_000
_KEEP_TRIED_LOG = 8
_TRIED_KEEP_KEYS = ("step", "room", "action_type", "name", "region", "gate_verdict", "ok", "error_code")
_WHEEL_RE = re.compile(r"bánh\s+số\s+[123]", re.IGNORECASE)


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


def _full_closeup_notes_block(ctx: StepContext, snapshot: Snapshot) -> str:
    """Bổ sung toàn văn các cận cảnh dài (> 420 ký tự) đã mở trong phòng hiện tại để tránh bị cắt cụt 520 ký tự ở seen_closeups."""
    mem = ctx.get("memory")
    if not isinstance(mem, Mapping):
        return ""
    notes = mem.get("_room_notes")
    if not isinstance(notes, Mapping) or not notes:
        return ""
    refs = snapshot.get("refs") or []
    open_name = ""
    for r in refs:
        if r.get("role") == "button" and str(r.get("name") or "").startswith("Cất lại:"):
            open_name = str(r.get("name") or "")[len("Cất lại:"):].strip()
            break
    chunks: list[str] = []
    for k, v in notes.items():
        val = str(v or "").strip()
        if not val or k == open_name:
            continue
        if len(val) > 360:
            chunks.append(f"- [{k}]:\n{val}")
    if not chunks:
        return ""
    return "\n\n<full_closeup_notes>\n" + "\n".join(chunks) + "\n</full_closeup_notes>"


def _stagnation_note(ctx: StepContext, snapshot: Snapshot) -> str:
    mem = ctx.get("memory")
    if not isinstance(mem, Mapping):
        return ""
    prog = mem.get("progress_log")
    tried = prog.get("tried_actions_log") if isinstance(prog, Mapping) else mem.get("tried_actions_log")
    if not isinstance(tried, list) or len(tried) < 3:
        return ""
    last_room = str(tried[-1].get("room") or "") if isinstance(tried[-1], Mapping) else ""
    recent: list[str] = []
    for entry in reversed(tried):
        if not isinstance(entry, Mapping):
            continue
        if last_room and str(entry.get("room") or "") != last_room:
            break
        name = str(entry.get("name") or "")
        if _WHEEL_RE.search(name):
            continue
        recent.append(str(entry.get("fingerprint") or name))
    window = recent[:12]
    if not window:
        return ""
    top_fp, top_cnt = Counter(window).most_common(1)[0]
    has_alert = bool(snapshot.get("alerts"))
    has_select = any(r.get("role") == "combobox" for r in (snapshot.get("refs") or []))
    notes: list[str] = []
    if top_cnt >= 3 or (has_alert and top_cnt >= 2):
        notes.append(
            f"⚠ CẢNH BÁO LẶP: Thao tác «{top_fp}» đã lặp {top_cnt} lần mà phòng chưa mở. "
            "DỪNG chuỗi lặp cũ — hãy kiểm tra lại toàn bộ thông số đã đọc (kể cả <full_closeup_notes>), "
            "cảnh báo <alerts>, hoặc mở đồ vật CHƯA từng xem / đổi sang phương án khác đúng với quy chế phòng này!"
        )
    if has_alert and has_select:
        notes.append(
            "⚠ LƯU Ý BIỂU MẪU CHỌN: Nếu bạn đổi ô chọn đầu tiên (phương thức bao gói), ô chọn thứ hai (ngăn tủ) "
            "sẽ bị đặt lại về trống trên trang — BẮT BUỘC phải chọn lại cả ô Ngăn Tủ trước khi bấm Xác nhận!"
        )
    return ("\n\n" + "\n".join(notes)) if notes else ""


_COMMIT_INPUT_RE = re.compile(
    r"^✓\s*ĐÃ CHẠY:\s*(select_ref|fill_ref|check_ref)\s+«([^»]+)»(?:\s+\[vùng:\s*[^\]]*\])?(?:\s*=\s*(.+))?$"
)


_FILLED_LINE_RE = re.compile(r"Các trường đã điền trên biểu mẫu hiện tại:\s*(\{[^\n]*\})")


def _sync_filled_form_summary(prompt: str, snapshot: Snapshot, ctx: StepContext) -> str:
    """Khi đề đổi tên nhãn ô chọn/nhập khiến `active_form_filled` của runtime bị thiếu hoặc rỗng `{}`,
    khôi phục trạng thái thực tế của các trường đang hiển thị từ lịch sử `✓ ĐÃ CHẠY:` trong phòng.
    """
    m_line = _FILLED_LINE_RE.search(prompt)
    if not m_line:
        return prompt
    try:
        existing = json.loads(m_line.group(1))
        if not isinstance(existing, dict):
            existing = {}
    except Exception:  # noqa: BLE001
        existing = {}
    refs = list(snapshot.get("refs") or [])
    visible_controls = {
        str(r.get("name") or "").strip(): str(r.get("role") or "")
        for r in refs
        if r.get("role") in ("combobox", "textbox", "checkbox") and str(r.get("name") or "").strip()
    }
    if not visible_controls:
        return prompt
    combobox_order = [
        str(r.get("name") or "").strip()
        for r in refs
        if r.get("role") == "combobox" and str(r.get("name") or "").strip()
    ]
    events = ctx.get("page_events") if isinstance(ctx, Mapping) else None
    if isinstance(events, Mapping) and events.get("form_rebuilt"):
        return prompt

    m_hist = re.search(
        r"Lịch sử hành động gần nhất trong phòng:\n(.*?)\n</room_context>",
        prompt,
        re.DOTALL,
    )
    if not m_hist:
        return prompt

    filled: dict[str, str] = {}
    first_combo = combobox_order[0] if len(combobox_order) >= 2 else ""
    for raw_line in m_hist.group(1).splitlines():
        line = raw_line.strip()
        if "KẾT LUẬN SAU SUBMIT" in line:
            filled.clear()
            continue
        m_act = _COMMIT_INPUT_RE.match(line)
        if not m_act:
            continue
        act_type, ctrl_name, raw_val = m_act.group(1), m_act.group(2).strip(), (m_act.group(3) or "").strip()
        if ctrl_name not in visible_controls:
            continue
        if act_type == "check_ref":
            val = "checked"
        else:
            if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in ("'", '"'):
                val = raw_val[1:-1]
            else:
                val = raw_val
        if first_combo and ctrl_name == first_combo and filled.get(first_combo) != val:
            # Đổi combobox đầu (vd. phương thức bao gói) sẽ dựng lại cụm và đặt combobox phụ về trống
            for other in combobox_order[1:]:
                filled.pop(other, None)
        filled[ctrl_name] = val

    if not filled:
        return prompt
    merged = dict(existing)
    existing_vals = {str(v) for v in existing.values()}
    for k, v in filled.items():
        if k not in merged and str(v) not in existing_vals:
            merged[k] = v
    if merged == existing:
        return prompt
    return prompt[: m_line.start()] + f"Các trường đã điền trên biểu mẫu hiện tại: {_compact_json(merged)}" + prompt[m_line.end() :]


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Nén prompt đầu vào bằng cách lược bỏ khoảng trắng JSON và lịch sử hành động cũ, giữ 100% bằng chứng & refs hiện hành."""
    _ = route
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt

    out = default_prompt
    out = _replace_xml_json_block(out, "delegation")
    out = _replace_xml_json_block(out, "progress_log", transform=_trim_progress_log)
    out = _replace_xml_json_block(out, "verified_facts")
    out = _compact_unverified_block(out)
    out = _replace_xml_json_block(out, "route_and_tools")
    out = _compact_interactive_refs(out)
    out = _sync_filled_form_summary(out, snapshot, ctx)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    extra_notes = _full_closeup_notes_block(ctx, snapshot)
    if extra_notes:
        out = out + extra_notes
    note = _stagnation_note(ctx, snapshot)
    if note:
        out = out + note

    if not out or len(out) > _MAX_PROMPT_CHARS:
        return default_prompt[:_MAX_PROMPT_CHARS]
    return out
