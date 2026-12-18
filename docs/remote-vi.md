# FreeHand cho máy chủ cá nhân

Nhánh này dành cho **một chủ tài khoản**. Chạy trong VM riêng, trên mạng riêng hoặc VPN,
với tên miền HTTPS riêng. Không mở cổng 8787 ra Internet. Đừng dùng chung hostname với dịch vụ khác.
Web UI có terminal và quyền quản lý cấu hình. Mỗi khóa điện thoại cũng có thể yêu cầu agent chạy Bash.
Lệnh của agent chạy với quyền của tài khoản dịch vụ và có thể đọc cả tệp đăng nhập của FreeHand.
Không gắn SSH key, Docker socket, thư mục cá nhân hoặc ổ đĩa chứa dữ liệu nhạy cảm vào VM.

## Cài đặt một lần

Ví dụ cho máy Linux mới đã có Git, Python 3.12, venv, systemd và Caddy. Thay
`ai.example.com` trong **cả hai** tệp mẫu bằng hostname của bạn.
Cấu hình DNS, chứng chỉ HTTPS và firewall phù hợp trước khi bật dịch vụ.
Chỉ cho phép thiết bị tin cậy kết nối qua VPN. Với DNS riêng, cần cấp chứng chỉ
phù hợp cho Caddy hoặc dùng reverse proxy HTTPS sẵn có, giữ nguyên Host và Origin.

```sh
git clone --branch remote-device https://github.com/phankhanhhung/FreeHand.git
cd FreeHand
sudo useradd --system --user-group --create-home --home-dir /var/lib/freehand --shell /usr/sbin/nologin freehand
sudo install -d -m 0755 /opt/freehand
sudo python3 -m venv /opt/freehand/.venv
sudo /opt/freehand/.venv/bin/python -m pip install .
sudo -u freehand -H /opt/freehand/.venv/bin/python -m freehand.remote setup hung
sudo install -m 0644 deploy/personal/freehand.service /etc/systemd/system/freehand.service
sudoedit /etc/systemd/system/freehand.service
sudo systemctl daemon-reload
sudo systemctl enable --now freehand
```

Mật khẩu tối thiểu 14 ký tự. Dùng mật khẩu riêng, ngẫu nhiên. Chạy lại `setup` sẽ thay mật khẩu,
hủy tất cả phiên web và khóa app. Không dùng mật khẩu OpenAI ở đây.

Ghép khối trong [Caddyfile](../deploy/personal/Caddyfile) vào cấu hình Caddy, đổi hostname,
kiểm tra bằng `sudo caddy validate --config /etc/caddy/Caddyfile`, rồi `sudo systemctl reload caddy`.
Nếu đã dùng proxy khác, chuyển tiếp HTTPS đến `http://127.0.0.1:8787`, tắt buffering cho SSE,
giữ Content-Length cho POST, không lưu cache, không log request body, cookie hay Authorization.
Mẫu systemd giới hạn ghi vào thư mục trạng thái và tệp tạm. Không chạy dịch vụ bằng root.

## Đăng nhập và kết nối lại

1. Trên điện thoại mở `https://ai.example.com`, đăng nhập tài khoản vừa tạo.
2. Mở **Settings → Models**, thêm kết nối **OpenAI Codex**, bấm **Sign in to Codex**.
3. Chỉ dùng mã của chính phiên bạn vừa khởi tạo. Mở liên kết xác minh của OpenAI, nhập mã
   và xác nhận đúng tài khoản. Nếu bị từ chối, kiểm tra quyền đăng nhập bằng mã thiết bị
   trong ChatGPT và chính sách workspace. Không gửi mã cho người khác.
4. Trở lại tab FreeHand và chờ hoàn tất. Đặt kết nối làm mặc định và chọn model mà tài khoản hỗ trợ.
   Nếu model gợi ý không hoạt động, nhập ID model hợp lệ trong Settings. Thử một cuộc trò chuyện mới.
5. Khi cần đăng nhập lại, mở kết nối Codex và làm lại bước xác minh. Kết nối ChatGPT gốc vẫn dùng
   callback cục bộ. Hai kết nối lưu phiên riêng, phiên làm việc cũ giữ cấu hình ban đầu.

Phiên web hết hạn sau 12 giờ hoặc khi dịch vụ khởi động lại. Đăng xuất ở **Devices → Sign out**.
Phiên Codex được lưu riêng trong `$FREEHAND_HOME/auth.json`. Dữ liệu hội thoại lưu trên máy chủ.
Trường hợp đổi tên miền, hãy đổi cả origin của dịch vụ và cấu hình proxy.

## App di động

Trong **Devices**, nhập tên riêng cho từng app như `iphone-chat`, chọn **Create key** và lưu khóa
ngay khi hiển thị. Khi mất điện thoại, chọn **Revoke** từ trình duyệt khác. Khóa đã thu hồi bị từ chối
ở yêu cầu tiếp theo. Tác vụ đang chạy có thể tiếp tục. Dùng ứng dụng tin cậy gửi request trực tiếp
từ thiết bị. Tránh app chuyển khóa và nội dung qua máy chủ của nhà cung cấp.

| Cấu hình app | Giá trị |
|---|---|
| Loại kết nối | OpenAI-compatible, Chat Completions |
| Base URL | `https://ai.example.com/v1` |
| API key | Khóa riêng bắt đầu bằng `fh-` trong Devices |
| Model | `freehand` |
| Stream | Bật hoặc tắt |
| Tools, ảnh, tự đặt tiêu đề bằng AI | Tắt |

Nếu app đã tự thêm `/v1`, chỉ nhập tên miền. Nếu app yêu cầu URL đầy đủ, dùng
`https://ai.example.com/v1/chat/completions`. App cần hỗ trợ endpoint tùy chỉnh, Bearer
và POST JSON. Không hỗ trợ app chỉ dùng Responses API hoặc app buộc gửi qua cloud của họ.

- `GET /v1/models` trả về tên định tuyến `freehand`.
- `POST /v1/chat/completions` nhận văn bản và lịch sử do app gửi, hỗ trợ SSE.
  Mỗi request tạo một phiên FreeHand và workspace mới. Lịch sử trước đó là văn bản trong prompt.
  Không đồng bộ thư mục, tệp, ID phiên hay chỉnh sửa giữa app và Web UI. Tắt tự động retry để tránh chạy lặp.
- Giới hạn 512 KiB/request, 2 tác vụ mobile đồng thời, 30 lượt agent và khoảng 15 phút mỗi request.
  Không hỗ trợ gọi tool do app định nghĩa, gửi ảnh, audio, thống kê usage hoặc áp đặt tham số sampling của app.
- Chỉ chấp nhận kết nối mặc định có auth rõ ràng là `codex` hoặc `chatgpt` và không dùng gateway.
  Khi gặp 503, kiểm tra kết nối mặc định. 401 thường là khóa app sai hoặc bị thu hồi.
  Hạn mức subscription và tùy chọn credits của tài khoản vẫn áp dụng.

## Nguồn và phạm vi thử nghiệm

Tách từ [issue #550](https://github.com/microsoft/FreeHand/issues/550) và
[commit của Nigel Stuke](https://github.com/nigel-upstart/FreeHand/commit/7a725d35889ddb4c24b88e867139749454c6a13b).
Không kèm Claude Console. Phần Codex thử nghiệm dùng OAuth client và backend của Codex,
khác với luồng [Sign in with ChatGPT cho OSS](https://developers.openai.com/siwc/token-sharing-open-source).
OpenAI có thể thay đổi hoặc từ chối kết nối. Đây không phải tích hợp được xác nhận hỗ trợ chính thức.
Các kiểm thử dùng OAuth và model giả lập. Chưa xác minh với tài khoản thật hoặc app cụ thể.
Cấu hình Caddy và systemd là mẫu triển khai, cần kiểm tra DNS, TLS và giới hạn mạng trên máy của bạn.
