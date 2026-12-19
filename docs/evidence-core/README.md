# Evidence Core · RFC 00

[Đọc bản PDF 8 trang](evidence-core.pdf) · [Đặc tả](DESIGN.md) · [Mô hình K](doorway.k)

Thiết kế đề xuất cho một lõi quản lý nguồn và điểm neo chứng cứ. Bộ đọc và phân tích từng định dạng
sẽ chạy dưới dạng plugin. Đây không phải bản công bố hỗ trợ IFC, DWG hoặc nhận diện ảnh.

## Một cửa, bốn nguồn

Tải thư mục này rồi mở `index.html` trực tiếp trong trình duyệt, không cần mạng hoặc máy chủ.
Năm tình huống hư cấu minh họa tác động của định danh và sai số đo. Các kết quả kf trong demo được
lưu sẵn; chuyển tình huống chỉ đổi kết quả đang xem, không chạy phần mềm K trong trình duyệt.

Để kiểm lại từ thư mục này, cần Python 3 và `kf` của kfoundation trên PATH hoặc đường dẫn `KF_BIN`:

```sh
KF_BIN=/absolute/path/to/kf python demo.py
```

Lệnh kiểm `doorway.k`, chạy năm tình huống và tạo lại `answers.json` cùng `index.html` từ `template.html`.
`--trust` chỉ dùng cho mô hình thử đi kèm trong bộ nhớ; hãy kiểm tra nội dung K trước khi chạy.

## Xuất tài liệu

Mở `evidence-core.html` để in A4, không lề, bật nền, bỏ tiêu đề và chân trang trình duyệt. Ví dụ trên Linux:

```sh
google-chrome --headless --no-pdf-header-footer --print-to-pdf="$PWD/evidence-core.pdf" \
  "file://$PWD/evidence-core.html"
```
