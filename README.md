# research-muse-protocol-intermediate

AI 3B Research — isolated lab study only. Not for production or commercial use.

Bản trung gian clean-room giữa hai trường hợp đã nghiên cứu:
- **muse-protocol-Spearworks**: đăng ký muse.ai bằng giao thức HTTP thuần, nhẹ và nhanh, nhưng thiếu vòng đời tài khoản.
- **reg-muse-ai**: tự động hóa trình duyệt, trọn vòng đời cookie/tài khoản, nhưng nặng và có cổng thẻ.

Bản trung gian giữ lõi giao thức HTTP và bổ sung những điểm Spearworks chưa có:
- Hộp thư tạm mail.tm tự tạo + tự lấy mã xác minh (chỉ lấy mã mới sau khi gửi).
- Kho tài khoản/cookie SQLite `accounts.db`, kiểm tra cookie sống/chết, đăng nhập lại bằng OTP.
- Dashboard cookie chỉ nghe 127.0.0.1.
- Pool proxy sticky, hạn mức thành công mỗi IP, danh sách proxy lỗi tự loại.
- Chuỗi mã mời tự nối hoặc một mã cố định; nhiều làn (workers).
- Ngữ nghĩa dừng batch khi bị từ chối nghiệp vụ/geo-gate, không đốt thêm email/IP.
- Smoke test ngoại tuyến mock mạng: `py intermediate.py smoke`.

Chưa có (cố ý, để Lab đo trước): giao diện desktop, Card vault/xác nhận tuổi bằng thẻ, giải CAPTCHA, nhiều nhà cung cấp mail tạm, báo cáo hành vi falco/caa.

## Chạy nhanh (Lab)
```powershell
py -m pip install -r requirements.txt
py intermediate.py smoke
copy config.example.json config.json
notepad config.json
py intermediate.py register
py intermediate.py check-all
py intermediate.py cookie-web
```

## Lệnh
- `register` — một tài khoản.
- `batch N` — N tài khoản, lanes + invite chain + proxy pool.
- `check-all` — kiểm tra cookie mọi tài khoản trong kho.
- `relogin <email>` — làm mới cookie bằng OTP, không proxy/thẻ/mã mời.
- `cookie-web` — dashboard localhost cổng 8765.
- `smoke` — kiểm tra ngoại tuyến, không chạm mạng.

## An toàn Lab
- Chỉ máy Lab/VM riêng, mạng tách khỏi sản xuất, tài khoản/email/proxy dùng một lần.
- `config.json`, `accounts.db`, `proxies.txt`, `bad-proxies.txt` chứa bí mật: đã nằm trong .gitignore, không commit, không gửi ra ngoài máy Lab.
- Nhật ký chỉ in độ dài cookie, không in giá trị cookie/token/mật khẩu.
- Trường giao thức suy ra từ tài liệu nghiên cứu; điểm chưa kiểm chứng chạy thật được ghi trong tài liệu hướng dẫn Lab kèm theo trên Drive.
