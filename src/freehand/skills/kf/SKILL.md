---
name: kf
description: >
  Biểu diễn tri thức bằng ngôn ngữ K và suy luận có kiểm chứng bằng `kf` (kfoundation): viết hoặc sửa tệp .k
  (quantity, concept, law, scenario, proposition), kiểm tĩnh, hỏi đáp có dẫn xuất, kiểm lời khẳng định, xuất OWL/Datalog,
  luồng gửi–duyệt qua kho SQLite. Dùng khi cần một câu trả lời chứng minh được từ luật và dữ kiện, không phải ước đoán.
---

# kf — ngôn ngữ K và bộ suy luận K-IR

Gọi `kf` qua trình chạy kèm skill này; nó tìm kfoundation từ mọi thư mục làm việc:

```bash
KF="$(dirname <đường dẫn tới SKILL.md này>)/scripts/kf"
"$KF" --help
```

Nguyên tắc: câu trả lời lấy từ `kf`, không tự tính rồi khẳng định. Nếu `kf` trả `undetermined`, nói còn thiếu gì
(nó nêu ra), đừng điền giá trị tự đoán.

## Các lệnh

Cờ chung đứng **trước** tên lệnh con: `--path DIR` (thêm thư mục tìm module), `--trust`, `--actor`, `--role`.

| Lệnh | Việc |
|---|---|
| `"$KF" check f.k` | kiểm tĩnh (cú pháp, kiểu, thứ nguyên, trạng thái…) rồi chạy thử cổng xác nhận; in `f.k: OK (module)`, hoặc `dòng:cột: E-XXX: …` + `hint:`, hoặc `refused at the confirmation gate: {…}` (vd. `inconsistent` kèm các mệnh đề mâu thuẫn); mã thoát 1 khi lỗi |
| `"$KF" --trust ask M -s Scenario` | chạy các câu `ask` của một scenario/case |
| `… ask M -s S -q "biểu thức"` | câu hỏi tự do trong ngữ cảnh S; `-q "why …"` để có giải thích; `-a "K"` thêm giả định |
| `… ask … --lang en` / `--json` | lời giải thích tiếng Anh / kết quả đầy đủ (mỗi câu hỏi một đối tượng JSON in liền nhau, không phải JSONL) |
| `"$KF" verify M -p Proposition` | kiểm lời khẳng định `derived from` của một proposition |
| `"$KF" print M` / `ir M --canonical` | văn bản K chuẩn tắc / K-IR JSON |
| `"$KF" export M --to owl\|datalog --report` | xuất, kèm báo cáo độ trung thực |

`M` là đường dẫn tệp `.k` hoặc tên module (`physics.ohm`). Thư viện có sẵn: `physics.ohm`, `physics.gas`,
`geometry.shapes`, `zoology.birds`. Module tự viết ở thư mục khác: `--path DIR` rồi gọi bằng tên, hoặc truyền thẳng
đường dẫn tệp (các `import` vẫn tìm trong thư viện và `--path`).

**`--trust` là bắt buộc để có câu trả lời** khi chạy một lần: nội dung nạp vào ở trạng thái `proposed` và bộ suy luận
chỉ dùng mệnh đề `confirmed`. Không có `--trust`, `ask` trả `undetermined` và in trên stderr các mệnh đề chưa dùng.
`--trust` nghĩa là người chạy đứng tên duyệt; chỉ dùng với nội dung chính bạn hoặc người dùng vừa soạn/đồng ý.
`check`, `print`, `ir`, `verify`, `export` không cần `--trust`.

## Đọc kết quả

Dòng đầu: `[logical] câu hỏi = giá trị`, rồi `premises:` và lời giải thích từng bước.

- `logical`: `proven`, `proven_by_default` (dựa trên luật `normally`; xem “ngoại lệ còn ngỏ”), `refuted`,
  `refuted_by_default`, `undetermined` (có `needs`: luật nào sẽ quyết định, thiếu thuộc tính nào), `undefined`
  (vd. mẫu số bằng 0; có `defined when`), `inconsistent` (tiền đề mâu thuẫn).
- `execution` (trong `--json`): `completed`, `timeout`, `solver_unknown`, `unsupported`, `error`. Khác `completed` thì
  không có `logical`; xem `known` và `witnesses`. Tăng `--timeout` (ms) nếu cần.
- Báo lại cho người dùng: giá trị, mức chắc chắn (`proven` hay chỉ `by_default`), tiền đề đã dùng, điều còn thiếu.

## Ngôn ngữ K (rút gọn)

Thụt lề hai dấu cách; chú thích `--`; một tệp một `module`, tên tệp `<module>.k`.

```k
module demo.circuit
import physics.ohm                      -- dùng lại quantity, concept, law của module khác

quantity Length
  dimension L                           -- thứ nguyên: M L T I … với số mũ, vd. M L^2 T^-3 I^-1
  unit metre "m"
quantity Area
  dimension L^2
  unit square_metre "m2" = metre * metre

concept Item
  has height: Length fixed              -- `fixed`: không đổi theo trạng thái, viết x.height (không có @)
  has steel: Bool fixed
  has code: Real fixed
concept Lamp is a OhmicResistor         -- kế thừa; thuộc tính không `fixed` đổi theo trạng thái: r.voltage@a

law HighItem                            -- luật chặt: `states`; luật mặc định: `normally states`
  for every x: Item
  given x.height > 4 m
  normally states x.code = 2
law SteelHigh overrides HighItem        -- ngoại lệ ưu tiên hơn luật mặc định
  for every x: Item
  given x.height > 4 m and x.steel = true
  states x.code = 3

scenario TwoStates
  let r: Lamp
  let a, b: State
  given unchanged r between a, b except resistance, current   -- voltage giữ nguyên từ a sang b
  given r.voltage@a > 0
  given r.resistance@a > 0
  given r.resistance@b = 2 * r.resistance@a
  ask r.current@b / r.current@a         -- giá trị: 1/2
  ask whether r.current@b < r.current@a -- đúng/sai
  ask why r.current@b / r.current@a     -- kèm giải thích

case Concrete of TwoStates              -- thêm dữ kiện vào một scenario có sẵn (phải nhất quán với nó)
  given r.voltage@a = 12 V
  given r.resistance@a = 4 Ω
  ask r.current@a                       -- 3 A
  ask r.current@b                       -- 1.5 A

proposition CurrentFalls
  for every r: OhmicResistor, a: State, b: State
  given r.voltage@a = r.voltage@b
  given r.voltage@a > 0
  given r.resistance@a > 0
  given r.resistance@b > r.resistance@a
  states r.current@b < r.current@a
  derived from OhmsLaw                  -- kiểm bằng `kf verify`

about Length
  label vi "chiều dài"
  note "…"
```

Quy tắc hay vấp (bộ kiểm tĩnh báo bằng mã lỗi kèm `hint:`):

- Mỗi công thức có đúng **một** phép so sánh (`=`, `!=`, `<`, `<=`, `>`, `>=`); tách `0 < x < 5` thành hai dòng
  `given` (E-SYN). Nối điều kiện bằng `and`, `or`, `not`.
- Hằng số cùng với đại lượng có thứ nguyên phải mang đơn vị: `6 V`, `4.2 m` (E-DIM). Số không đơn vị chỉ dành cho `Real`.
- Thuộc tính đổi theo trạng thái cần `@state`; thuộc tính `fixed` thì không (E-STATE).
- `overrides` không được tạo vòng (E-PRIO). Hai luật `normally` trái nhau mà không có `overrides` cho kết quả
  `_by_default` theo nhiều cách giải, không phải lỗi.
- Không có kiểu liệt kê: mã hóa bằng số `Real` và ghi chú nghĩa trong `--` hoặc `about … note`.
- Mẫu tốt nhất để bắt chước: `"$KF" print physics.ohm`, `"$KF" print zoology.birds`; các tệp ở `tests/fixtures/`
  của kfoundation (vd. `est.q1.k`, `est.q2.k` cho luật mặc định và ngoại lệ).

Quy trình: viết tệp → `check` cho tới khi `OK` → `--trust ask` → nếu `undetermined`/`inconsistent`, sửa dữ kiện hoặc
luật (không ép kết quả) → báo lại kết quả cùng tiền đề.

## Kho lưu và duyệt (khi người dùng muốn giữ tri thức lại)

```bash
"$KF" --actor an --role author save my.module --db kb.sqlite          # vào kho ở proposed
"$KF" review --db kb.sqlite                                           # đang chờ duyệt
"$KF" --actor chi --role approver review --db kb.sqlite --confirm my.module
"$KF" ask my.module -s S --db kb.sqlite                               # không cần --trust nữa
"$KF" --actor chi --role approver review --db kb.sqlite --retract my.module/S/g1
```

Vai trò: `owner` (mặc định, đủ quyền), `author` (không duyệt được), `approver`, `editor`, `plugin` (không rút được).
Thiếu quyền → `E-AUTH`. Đừng tự duyệt thay người dùng trong một kho dùng chung; hỏi trước.

`kf nl "câu hỏi"` dịch ngôn ngữ tự nhiên sang K bằng Claude (cần `ANTHROPIC_API_KEY`); trong harness này nên tự viết
K rồi `check`, vì bạn kiểm được bản dịch của chính mình.
