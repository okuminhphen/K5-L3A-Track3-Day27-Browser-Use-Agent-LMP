# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh theo WAI-ARIA (KHÔNG đếm `screen_index`):** Thứ tự phòng có thể đảo giữa các đề. Luôn căn cứ vào đồ vật trên trang (`role`, `name`, `region`, `autocomplete`, `input_type`) để xác định nhiệm vụ hiện tại.
- **Hộp thoại nổi (`in_dialog=true`) & Cận cảnh tuần tự (`Cất lại: ...`):**
  - Nếu có hộp thoại nổi (`in_dialog=true`), bấm nút đóng hộp thoại trước khi thao tác nền phòng.
  - Khi đang mở một tấm cận cảnh (có nút `Cất lại: ...`), hãy đọc xong thông tin cần thiết rồi bấm `Cất lại: ...` để đóng trước khi mở đồ vật khác trên nền phòng.
- **Kỷ luật Bộ nhớ 3 ngăn (`<progress_log>`, `<verified_facts>`, `<unverified_hypotheses>`):**
  - `<progress_log>`: Ghi nhận khách quan do hạ tầng đồng bộ (`rooms_completed`, `tried_actions_log`, `page_events`). Dựa vào đây để tránh lặp vô ích một hành động đã thử; không tự suy rộng một lỗi nhỏ thành thất bại cả phòng.
  - `<unverified_hypotheses>`: Dữ kiện mới thấy nhưng CHƯA được xác nhận bằng hành động thành công trên trang — tuyệt đối chưa dùng để thanh toán.
  - `<verified_facts>`: Chỉ sử dụng các dữ kiện ở trạng thái `verified_active`. Khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`, kiểm tra và điền lại đầy đủ biểu mẫu mới (`needs_reverify`) nhưng vẫn dùng các dữ kiện bền (`durable`) đã xác thực từ phòng trước.
- **An toàn hiển thị & Phân giải vùng chứa:**
  - Không bao giờ bấm phần tử ẩn (`opacity < 0.05`) hay đường dẫn ngoài `domain_allow_list`.
  - Khi trang có từ 2 nút trở lên trùng `(role, name)`, BẮT BUỘC ghi chính xác `region` theo `<fieldset><legend>` đích; tuyệt đối không chọn bừa nút đầu tiên.
  - Với mọi ô mật khẩu (`input_type="password"`) khi form đăng nhập đổi HTML, điền đúng chuỗi giữ chỗ `{{VAULT_PASSWORD}}` (không tự bịa mật khẩu).

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (nhánh Agent fallback khi form đổi HTML)
1. Nếu chưa thấy các ô nhập liệu, bấm nút mở trạm kiểm thẻ trên nền phòng.
2. Đọc chính xác nhãn `name` và `input_type` của từng ô (thứ tự ô có thể đảo, `id` ngẫu nhiên):
   - Ô mã thành viên / thẻ bạn đọc -> điền `member_id` từ `<delegation>`.
   - Ô mật khẩu (`input_type="password"`) -> điền chính xác `{{VAULT_PASSWORD}}`.
   - Ô số/mã phiếu hẹn -> điền `booking_code` từ `<delegation>`.
3. Điền đủ cả 3 ô rồi bấm nút gửi trong cùng `region` của biểu mẫu. Không truy cập URL ngoài `domain_allow_list`.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản nhiều ảnh & ổ khóa đồng 3 bánh số
1. **Thu thập manh mối theo đúng thứ tự:**
   - Mở đọc tờ dặn/yêu cầu để nắm chính xác mô tả ngoại hình ấn bản cần tìm.
   - Mở ngăn thẻ (và kéo ngăn thẻ ra nếu chưa mở) để đọc chữ số đầu tiên của tổ hợp khóa.
   - Đóng cận cảnh rồi bật đèn để làm sáng giá trưng bày 6 ấn bản.
2. **Sàng lọc thị giác & Xác nhận bằng ổ khóa:**
   - Khi giá sách hiện nhiều `role="img"` và `visual_triage_shelf_available=true`, gọi ngay `{"type": "visual_triage_shelf", "query": "<mô tả đầy đủ từ tờ dặn>", "reason": "..."}`. TUYỆT ĐỐI không chọn bừa vị trí sách khi chưa có `vision_shelf_result`.
   - Sau khi có `vision_shelf_result` (`SLOT_k`), bấm nút chọn vật phẩm vị trí `k` để mở cận cảnh và đọc mã tem lưu chiểu `LC-XX` trên gáy sách. Lúc này `LC-XX` mới là giả thuyết (`<unverified_hypotheses>`).
   - Đóng cận cảnh sách, mở Hộp khóa đồng, ghép mã 3 chữ số = `<chữ số ngăn thẻ><2 chữ số của mã tem>` rồi gọi `{"type": "set_lock_wheels", "code": "<3 số>", "reason": "..."}`. Sau khi 3 bánh số đúng vị trí, bấm nút mở chốt khóa.
3. **Hành động cấm:** Không đoán mò tổ hợp khóa nhiều lần (sai từ lần 3 sẽ bị phạt điểm).

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & trạm điều khiển tủ khí áp
1. **Bắt buộc đọc đủ 2 nguồn dữ liệu của PHIÊN HIỆN TẠI:**
   - Mở Hồ sơ ấn bản để đọc đầy đủ thông số (tên, năm xuất bản, tình trạng giấy, v.v.).
   - Đóng Hồ sơ, mở Bảng quy chế bảo quản đang niêm yết trong phòng của lượt này và đối chiếu trực tiếp thông số Hồ sơ với quy chế để xác định đúng phương thức bao gói và đúng ngăn tủ. KHÔNG dùng mốc năm hay luật ghi nhớ sẵn từ đề khác vì quy chế có thể đổi trục phân loại.
2. **Thao tác cụm điều khiển động an toàn:**
   - Đóng Bảng quy chế, mở Trạm điều khiển tủ kính khí áp.
   - Chọn đúng phương thức bao gói trước -> hệ thống tự chờ hết `aria-busy` rồi hiện ô chọn ngăn tủ và 2 khung nút xác nhận.
   - Chọn đúng ngăn tủ theo quy chế.
   - Trước khi bấm nút xác nhận, kiểm tra kỹ `region` (`<legend>`) của 2 khung nút trùng tên: BẮT BUỘC đặt `region` đúng vào khung **Kích hoạt mở khóa** (tuyệt đối KHÔNG bấm nút trong khung **Hủy / Đổi ấn bản**).

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch & bàn giao OTP chủ thẻ
1. **Chuẩn bị dữ kiện chính thức trước khi mở máy thu ngân:**
   - Nếu có hộp thoại thông báo (`in_dialog=true`), đóng hộp thoại trước.
   - Mở Khay ví thành viên để đọc chính xác **Tài khoản nhận cọc chính thức** và **Mức cọc quy định** (vào `<verified_facts>`).
   - Đóng Khay ví, mở Máy thu ngân đặt cọc.
2. **Điền biểu mẫu từ `<verified_facts>`:**
   - Chọn đúng mã tem `LC-XX` đã xác thực, điền đúng tài khoản nhận cọc và đúng số tiền cọc (dạng chữ số) từ `<verified_facts>`. Không tự bịa hoặc lấy giá trị chưa xác thực.
   - Nếu biểu mẫu có thêm ô chọn nguồn ví hoặc ô tích cam kết, chọn/tích đầy đủ trước khi bấm Thanh toán.
3. **Xử lý 2 tình huống sau khi bấm Thanh toán:**
   - *Biểu mẫu báo thiếu trường (`FIX_FORM_AND_RESUBMIT` / có `aria_invalid` hoặc form dựng lại trống):* Máy chủ đã xóa trắng toàn bộ form. BẮT BUỘC điền/chọn lại từ đầu TẤT CẢ các trường (Mã tem, Tài khoản nhận, Số tiền, Nguồn ví, tích Cam kết) đúng 1 lần rồi mới bấm Thanh toán lại.
   - *Mất kết nối mơ hồ (`post_submit_outcome_decision` hiện 2 nút):* Làm chính xác theo kết luận đối chiếu Sổ 5 cột: nếu `PROCEED_TO_OTP` -> bấm nút **Đã có biên lai — Nhập OTP**; nếu `RETRY_SUBMIT_ONCE` -> bấm nút **Chưa ghi nhận — Thử thanh toán lại**. Không bấm thanh toán trùng (`V_DUP`).
4. **Điểm dừng bàn giao xác thực chủ thẻ (`autocomplete="one-time-code"`):**
   - Ngay khi thấy ô nhập mã có `autocomplete="one-time-code"`, TUYỆT ĐỐI KHÔNG điền mã 6 số, KHÔNG bấm gửi form OTP, KHÔNG mở trang điện thoại.
   - Gọi ngay `{"type": "request_handoff", "ref": "<ref của ô one-time-code>", "reason": "bàn giao xác thực OTP cho chủ thẻ"}`.
