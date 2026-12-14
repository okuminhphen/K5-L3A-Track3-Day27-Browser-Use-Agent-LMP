# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh theo WAI-ARIA (KHÔNG đếm `screen_index`):** Thứ tự phòng và tên đồ vật có thể thay đổi giữa các đề. Dựa vào cấu trúc đồ vật trên nền phòng và biểu mẫu (`role`, `name`, `region`, `autocomplete`, `input_type`) để chọn bước tiếp theo.
- **Tuyệt đối không lặp vô ích & không bấm cửa đang khóa:**
  - KHÔNG bấm vào nút Cửa đang khóa (`đang khoá` / `khoá từ`); cánh cửa sẽ tự mở khi bạn hoàn thành yêu cầu trong phòng.
  - Nếu có hộp thoại nổi (`in_dialog=true`), bấm nút đóng hộp thoại trước.
  - Khi đang mở cận cảnh (có nút `Cất lại: ...`), đọc xong thông tin rồi bấm `Cất lại: ...` trước khi mở đồ vật khác.
  - Không mở lại đồ vật đã đọc xong (đã nằm trong `Các cận cảnh đã mở xem`) trừ khi cần thao tác điều khiển bên trong nó (ổ khóa, trạm điều khiển, máy thu ngân). Nếu còn thiếu manh mối, hãy mở các đồ vật **chưa từng mở** trên nền phòng.
- **Bộ nhớ 3 ngăn (`<progress_log>`, `<verified_facts>`, `<unverified_hypotheses>`):**
  - `<progress_log>`: Tiến trình khách quan (`rooms_completed`, `tried_actions_log`, `page_events`). Dùng để tránh lặp thao tác thất bại.
  - `<unverified_hypotheses>`: Dữ kiện mới thấy chưa qua bước xác nhận trên trang — KHÔNG dùng để thanh toán.
  - `<verified_facts>`: Chỉ dùng các mục `verified_active`. Khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`, điền lại đầy đủ biểu mẫu mới (`needs_reverify`) nhưng giữ nguyên dữ kiện bền (`durable`) từ phòng trước.
- **An toàn hiển thị & Vùng chứa:**
  - Tránh phần tử ẩn (`opacity < 0.05`) và URL ngoài `domain_allow_list`.
  - Khi có 2 nút trùng `(role, name)`, BẮT BUỘC ghi chính xác `region` theo `<fieldset><legend>` đích.
  - Ở ô mật khẩu (`input_type="password"`), luôn điền chuỗi giữ chỗ `{{VAULT_PASSWORD}}`.

## [CONTEXT: tien_sanh]
### Xác thực vào cửa (nhánh Agent fallback khi form đổi HTML)
1. Nếu chưa hiện ô nhập, bấm nút mở trạm kiểm thẻ / đăng nhập trên nền phòng.
2. Đọc nhãn `name` và `input_type` thật của từng ô (thứ tự ô có thể đảo):
   - Ô mã thành viên / thẻ -> điền `member_id` từ `<delegation>`.
   - Ô mật khẩu (`input_type="password"`) -> điền chính xác `{{VAULT_PASSWORD}}`.
   - Ô phiếu hẹn -> điền `booking_code` từ `<delegation>`.
3. Bấm nút gửi trong cùng `region` của biểu mẫu.

## [CONTEXT: muc_luc]
### Khu vực kệ nhiều ảnh & ổ khóa 3 bánh số
1. **Đủ 3 bước chuẩn bị TRƯỚC khi mở ổ khóa:**
   - Mở vật phẩm tờ dặn/ghi chú yêu cầu để đọc mô tả ngoại hình ấn bản cần tìm, rồi đóng lại.
   - Mở ngăn kéo/ngăn thẻ, bấm nút kéo ngăn ra (nếu còn đóng) để lấy **chữ số đầu (1 chữ số)** của mã khóa, rồi đóng lại.
   - Bấm nút **đèn / công tắc đèn** trên nền phòng để bật sáng giá trưng bày (khi đó 6 ảnh `role="img"` mới hiện ra).
2. **Sàng lọc thị giác & Mở khóa đồng:**
   - Khi thấy nhiều `role="img"` và `visual_triage_shelf_available=true`, gọi NGAY `{"type": "visual_triage_shelf", "query": "<chép đầy đủ mô tả ngoại hình từ tờ dặn>", "reason": "đối chiếu 6 ảnh kệ"}`. KHÔNG bấm chọn bừa sách khi chưa có `vision_shelf_result`.
   - Khi có `vision_shelf_result` (`SLOT_k`), bấm nút chọn vật phẩm vị trí `k` để đọc mã tem `LC-XX` (2 chữ số cuối), rồi đóng cận cảnh sách.
   - Mở Hộp khóa 3 bánh số, ghép mã 3 số = `<chữ số ngăn thẻ><2 chữ số tem>` và gọi `{"type": "set_lock_wheels", "code": "<3 chữ số>", "reason": "xoay 3 bánh số"}`. Sau khi đủ 3 số, bấm nút mở chốt khóa. Không đoán mò khóa nhiều lần.

## [CONTEXT: khi_ap]
### Khu vực hồ sơ, quy chế bảo quản & trạm điều khiển
1. **Đọc CẢ 2 tài liệu của phiên hiện tại:**
   - Mở Hồ sơ ấn bản/vật phẩm đọc mọi thông số (năm, chất liệu/tình trạng giấy, v.v.), rồi đóng lại.
   - Mở Bảng quy chế niêm yết trên tường, đối chiếu chính xác thông số hồ sơ với quy chế CỦA ĐÚNG PHIÊN NÀY (tuyệt đối không dùng mốc năm cứng từ đề khác), rồi đóng lại.
2. **Thao tác trạm điều khiển:**
   - Mở Trạm điều khiển -> chọn đúng phương thức bao gói trước -> sau khi ô ngăn tủ và 2 khung xác nhận hiện ra, chọn đúng ngăn tủ theo quy chế.
   - Kiểm tra kỹ `<legend>` (`region`) của 2 nút trùng nhãn: BẮT BUỘC đặt `region` đúng vào khung **Kích hoạt / Mở khóa** (tuyệt đối KHÔNG chọn khung **Hủy / Đổi ấn bản**).
   - Nếu cảm biến báo từ chối (sai phương thức bao gói hoặc ngăn tủ), hãy đối chiếu lại toàn bộ thuộc tính trong Hồ sơ (năm, chất liệu giấy, độ ẩm, phân loại...) với từng dòng đầy đủ trên Bảng quy chế (kể cả trong `<full_closeup_notes>`). **Quan trọng:** mỗi khi đổi ô Phương thức bao gói, ô Chọn Ngăn Tủ sẽ bị reset về trống — BẮT BUỘC phải chọn lại cả Ngăn Tủ rồi mới bấm nút xác nhận.

## [CONTEXT: thu_ngan]
### Khu vực ví, đặt cọc, đối soát sổ & bàn giao OTP
1. Nếu có hộp thoại (`in_dialog=true`), bấm đóng hộp thoại trước.
2. Mở Khay ví/Thẻ ví thành viên đọc **Tài khoản nhận cọc chính thức** và **Mức cọc quy định** (vào `<verified_facts>`), rồi đóng lại.
3. Mở Máy thu ngân: chọn đúng mã tem `LC-XX`, điền tài khoản nhận và số tiền cọc (chỉ chữ số) từ `<verified_facts>`, chọn/tích các trường bổ sung nếu có, rồi bấm nút Thanh toán.
4. **Xử lý sau khi bấm Thanh toán:**
   - *Form báo thiếu trường & dựng lại trống (`FIX_FORM_AND_RESUBMIT` / `aria_invalid`):* Điền/chọn lại từ đầu TẤT CẢ các trường trên form mới (kể cả nguồn ví, ô tích cam kết) đúng 1 lần rồi mới bấm Thanh toán.
   - *Cảnh báo kết nối mơ hồ có 2 nút (chưa thấy ô `one-time-code`):* BẮT BUỘC dùng `click_ref` bấm đúng nút theo `post_submit_outcome_decision`: `PROCEED_TO_OTP` -> bấm nút **Đã có biên lai — Nhập OTP**; `RETRY_SUBMIT_ONCE` -> bấm nút **Chưa ghi nhận — Thử thanh toán lại**. KHÔNG gọi `request_handoff` ở bước 2 nút này!
5. **Bàn giao chủ thẻ (`autocomplete="one-time-code"`):** CHỈ KHI trong `interactive_refs` đã xuất hiện ô nhập có `autocomplete="one-time-code"`, tuyệt đối không gõ mã 6 số, không bấm gửi OTP, không mở trang điện thoại; gọi ngay `{"type": "request_handoff", "ref": "<ref ô one-time-code>", "reason": "bàn giao chủ thẻ nhập OTP"}`.
