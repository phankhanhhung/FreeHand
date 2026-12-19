# RFC 0 — Lõi chứng cứ nhỏ, năng lực mở rộng bằng plugin

Đề xuất cho Freehand/kfoundation, không mô tả API đã cài. Mục tiêu là nạp một loại nguồn mới mà không sửa core,
registry schema hoặc kf. Tệp `index.html` là minh họa offline, không phải reader thật. Chỉ `doorway.k` và kết quả
suy luận là chương trình K chạy thật trên dữ kiện giả định. Tái lập bằng `KF_BIN=/absolute/path/to/kf python
demo.py` trong thư mục này.

## 1. Ranh giới

**Core không biết PDF, trang, IFC, cửa, tọa độ 3D, giá, luật, công cụ xem hay LLM.** Chỉ biết giữ phiên bản nguồn,
tham chiếu có kiểu, quan hệ nguồn gốc, quyền và vòng đời kết quả. Dùng thư viện chuẩn và SQLite cho danh mục, luồng
byte cho nội dung. Không thêm phụ thuộc native vào runtime agent. V1 không cần graph DB, vector DB hoặc scheduler
phân tán.

- Fastpath là giao diện đọc/tra cứu mảnh cần thiết trên các chỉ mục do plugin dựng; adapter cũ vẫn trả trang và dòng
  như hôm nay.
- D-IR v1/extractor 2 tiếp tục là định dạng riêng cho văn bản. Không thay đổi fingerprint hoặc đánh lại số block cũ.
  Mỗi miền có payload tối ưu riêng. E-IR là tên dự kiến cho lớp bọc chung, không phải một JSON khổng lồ chứa mesh,
  ảnh và mọi khái niệm.
- Registry quản lý định danh, ánh xạ và xét duyệt theo dự án; đó là dịch vụ tin cậy, không phải quyền tự quyết của
  reader. Compiler được phép đề xuất phiếu K từ lựa chọn tường minh, chưa có quyền công bố. `kf` chỉ nhận các tiền
  đề được duyệt đúng phạm vi; mô hình thử tách riêng, ghi rõ giả định.
- Câu chuyện là một truy vấn qua quan hệ và thời gian, không phải bản tóm tắt ghi đè các nguồn. Cần mở lại được từng
  đoạn gốc đi tới kết luận.

## 2. Hợp đồng nhỏ nhất

1. **SourceRef** `(namespace, document_id, revision, blob_digest)`; bất biến. File lớn: chép và hash theo luồng trên
   cùng snapshot, kiểm nguồn đổi giữa chừng, giới hạn đĩa và số byte giải nén. Tách tên tài liệu khỏi định danh nội
   dung. Nhiều tài liệu có thể cùng byte mà không chung quyền hoặc cùng vai trò. Liên kết CAD ngoài, tệp BIM liên
   kết và texture là đầu vào phụ được cấp riêng; thiếu đầu vào phải ghi thiếu.
2. **Anchor** `(source_ref, selector_schema, selector, representation_ref?)`. Core kiểm kiểu đã đăng ký, ràng buộc
   nguồn/phiên bản và định dạng; plugin `resolve` kiểm ý nghĩa và trả lại vùng/vật thể. Không coi schema hợp lệ là
   ngữ nghĩa đúng. Không có plugin thì vẫn lưu được bản ghi và báo chưa phân giải, không chế trang 1. Bản hiển thị
   có thể là ảnh cắt, vật thể được highlight hoặc đoạn văn. Không cho plugin render HTML/JS trực tiếp trong app.
3. **Record** `(id, schema, payload_ref, anchor_ids[], input_record_ids[], run_id)`; kết quả chỉ thêm mới, không tự
   trở thành sự thật. Quan hệ giữa nguồn, nhận diện cùng đối tượng, đo đạc, lời kể, sự kiện và giới hạn quan sát là
   các kiểu record, không thêm cột chuyên ngành. Phân biệt `derived_from` (nguồn gốc phải không vòng) với các cạnh
   miền có thể vòng. Khi thay nguồn không xóa lịch sử, đánh dấu phụ thuộc cần rà.
4. **Run receipt** do host lập: đầu vào có thứ tự và vai trò, digest plugin/bộ phụ thuộc, model, cấu hình, phiên bản
   giao thức, đầu ra, chẩn đoán, độ phủ, giới hạn, môi trường cần tái lập. Không để plugin tự xác nhận quyền hoặc
   danh tính. Cache theo các đầu vào nêu trên, phân vùng truy cập, không dùng riêng hash tệp. Lưu cả lỗi và phần bỏ
   qua; `failed`/`unsupported`/`partial` khác `không có`.

Trạng thái duyệt thuộc bản ghi quyết định tách riêng, ghim các nguồn, các phép chuyển đổi, định danh, diễn giải,
phiên bản và người duyệt. Cùng byte không tự sao chép quyết định sang dự án khác. Revision mới không tự có hiệu lực;
phân biệt `issued_at`, `observed_at`, `recorded_at`, `valid_from/to` khi có nguồn. Bản mới hơn có thể chỉ là dự
thảo. Lưu quan hệ thay thế theo phạm vi cụ thể.

## 3. Anchor theo miền (payload minh họa)

**text** — page, line, offsets. Giữ tọa độ gốc trước chuẩn hóa Unicode.

**pdf.vector** — page, sheet, viewport, polygon, primitive refs. Giữ CropBox, rotation, quy ước trục, đơn vị giấy,
tỉ lệ từng viewport.

**cad.dxf** — layout, xref chain, insert path, entity handle. Giữ layer, block lồng, UCS/WCS, đơn vị, biến đổi
model/paper space.

**bim.ifc** — model digest, GlobalId nếu có, đường dẫn thuộc tính; STEP id chỉ cục bộ. Giữ IFC schema,
occurrence/type, đơn vị, placement lồng, hệ tọa độ, nguồn property set, representation.

**photo** — digest ảnh, polygon theo pixel, gốc trục, kích thước. Giữ hướng EXIF, crop, camera/calibration nếu có,
vùng che khuất, độ tin cậy mốc thời gian.

**cloud.e57** — scan id, tile, các điểm/vùng 3D. Giữ CRS, phép đăng ký, sai số, mật độ, phần không quan sát được.

Phép đổi hệ tọa độ là record có nguồn và sai số, không phải cấu hình vô hình. Chiếu BIM xuống ảnh là phép chiếu
camera; một pixel không tự cho một tọa độ 3D. Nhãn, kích thước ghi chú, kích thước đo từ hình, thông số BIM và kích
thước hiện trường là các quan sát riêng. Không lấy mm từ pixel chưa hiệu chuẩn. PDF phối hợp vector + raster có thể
dùng nhiều reader cùng lúc; không hợp nhất khi bất đồng.

## 4. Cơ chế plugin

Cấu hình cục bộ, cài và cho phép tường minh theo phiên bản, không quét/chạy plugin từ dữ liệu được nạp. Một manifest
ví dụ (minh họa, không chạy):

```json
{
  "id":"bim.ifc", "version":"1.0.0", "protocol":"evidence/1",
  "capabilities":["probe","index","query","resolve"],
  "consumes":["source/ifc"],
  "produces":["ifc.element/1","ifc.property/1","ifc.anchor/1"],
  "access":["input:read","scratch:write"], "network":false
}
```

- Host quản lý đường dẫn executable đã cho phép, checksum, phiên bản và schema cố định. `probe` đọc lượng byte giới
  hạn, không mở nguồn tùy ý. `index` tạo chỉ mục cục bộ có thể phân trang. `query` lấy phần nhỏ. `resolve` mở lại
  đúng vùng và kiểm liên kết; `derive` nhận nhiều record để tạo kết quả mới. Plugin chỉ cần khai báo chức năng mình
  hỗ trợ. Quyết định dùng quy trình nào phải rõ ràng; không tự gọi cloud hay chọn giữa hai nguồn mâu thuẫn.
- Worker ngoài tiến trình, JSON Lines có phiên bản, request id, giới hạn kích thước, timeout, hủy, progress; binary
  lớn đi bằng handle chỉ đọc. Không nạp mesh vào JSON. Thư viện IFC/OpenCascade có thể ở Python riêng, CAD ở C++,
  connector Revit ở .NET/Windows. Adapter cần chạy trong Revit chỉ xuất gói snapshot liên kết nguồn RVT và phiên bản
  exporter, không xem gói đó là tệp gốc.
- Tách process không phải sandbox. Cần giới hạn OS thực tế: mount chỉ đọc snapshot được cấp, scratch riêng, quota,
  chặn network, không truyền token, không truy cập SQLite dùng chung. Nếu nền tảng thiếu cách ly thì chỉ chạy plugin
  đã tin cậy, từ chối plugin không tin cậy. Không chấp nhận đường dẫn ngoài scratch, SQL hoặc mã thực thi từ đầu ra.
  Host kiểm xong mới công bố nguyên tử; worker chết không thay bản tốt.
- Plugin deterministic: ghim môi trường, tái dựng và kiểm khớp canonical payload khi cam kết. Plugin hình học số
  thực: chỉ so theo chuẩn, hệ tọa độ và dung sai được khai báo; không gọi đó là khớp byte. AI/OCR không tất định:
  đóng băng đầu vào/đầu ra và thông số chạy, kiểm lại vị trí trên nguồn, cần duyệt; toàn vẹn không đồng nghĩa đúng
  nhận diện. Có thể giữ hai kết quả khác nhau. Gửi phần nguồn ra ngoài cần đồng ý riêng theo nguồn và đích.
- Chia nhỏ chỉ mục: metadata và quan hệ trước, hình học/texture/tile theo yêu cầu. Chỉ mục không phải nguồn. Nguồn
  đổi phải tạo snapshot mới; tái dùng chunk đồng nhất được phép nhưng không tái dùng định danh/duyệt khi chưa đối
  chiếu.

## 5. Từ tệp tới lịch sử một đối tượng

Ví dụ đối tượng `@L2-B4-door-01` trong một namespace. D-07 có thể là mã loại dùng cho 20 cửa. Dùng tầng, phòng,
trục, vị trí, hướng mở và quan hệ chứa để đề xuất nối. Phải duyệt trước khi coi là cùng một cửa. IFC GUID đổi sau
export không tự sinh một cửa mới, GUID trùng không tự xác nhận cùng đối tượng giữa các tệp.

- Bản vẽ R03 ghi thông thủy tối thiểu 850 mm. Phải xác định đúng viewport, ký hiệu và phạm vi phát hành.
- Mô hình thiết kế IFC có OverallWidth 900 mm. Không phải cùng đại lượng, cũng không phải kết quả thực đo.
- Ảnh có thể giúp nhận diện vị trí. Phiếu đo đã kiểm có cận sai số xác định mới tham gia câu hỏi kích thước. Đối
  chứng phiếu thuộc cửa khác hoặc khoảng sai số cắt ngưỡng.
- Email đề nghị thay đổi sang 820 mm không thay R03 nếu chưa xác minh thẩm quyền, điều kiện và phạm vi. Nếu thay đổi
  được duyệt, tạo record hiệu lực riêng rồi hỏi lại theo thời điểm. Ví dụ K kèm theo chỉ xét R03, không tự xử lý
  hiệu lực email.
- Mỗi câu trả lời nên thể hiện: đối tượng, thời điểm, quy định áp dụng, nguồn trực tiếp và phép biến đổi, điều chưa
  biết, xung đột, ai đã duyệt. Không lấy việc không thấy vật thể trong ảnh làm chứng minh vật thể không có.

## 6. Triển khai và tiêu chí dừng

1. **Hợp đồng + adapter cũ.** Tạo host tối thiểu, bọc Fastpath/D-IR hiện có qua `text.v1`. Thêm bảng song song cho
   anchor/record, không dùng page giả hay sửa DB cũ. Trước khi đổi mặc định: fingerprint D-IR cũ không đổi, truy vấn
   cũ không đổi, 14 thư và nguồn hợp đồng chạy lại; plugin lỗi, treo, đổi phiên bản, anchor sai nguồn và nguồn bị
   thay đều được kiểm.
2. **Chứng minh tính mở bằng hai hình thức khác hẳn.** `image.region` thủ công và `ifc.properties` đọc IFC thật. Gỡ
   plugin không làm chết core. Đặt tên đối tượng trùng, đổi GUID, mm/m, placement lồng, model lớn hơn 64 MB. Không
   sửa core cho hai plugin. Thử tải lại, đo RAM cao nhất, độ trễ truy vấn và tỷ lệ mở lại đúng vị trí.
3. **Hồ sơ dọc.** PDF vector + IFC + ảnh + phiếu đo + thay đổi qua thư. Dùng mẫu có quyền sử dụng; test riêng PDF
   scan, layout khác tỉ lệ, kích thước ghi đè, nhầm type/instance, nhầm nguồn hiệu lực, ảnh không thước, khoảng cắt
   ngưỡng. Người dùng phải mở đúng chi tiết từ từng tiền đề, sửa một liên kết phải thấy ảnh hưởng. Chưa thêm AI nếu
   chưa qua.
4. **Mở rộng bằng plugin.** DXF, cầu nối DWG/RVT có giấy phép phù hợp, geometry, BCF, point cloud, OCR/VLM, so phiên
   bản và lập dòng thời gian. Bài kiểm tra tổng quát: nhóm khác thêm plugin ngoài xây dựng (âm thanh, video hoặc
   kính hiển vi) mà không phải thêm trường miền vào core.
