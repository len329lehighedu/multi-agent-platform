# Báo cáo qua đêm: 15 đến 16/12/2026

Mục tiêu đêm qua: agents tự vượt qua lỗi, từ một prompt build ra module MVP hoàn chỉnh, không bao giờ để người dùng
gặp cảnh "lỗi, bấm retry". Ngân sách cho đợt này là $10. Chi tiết từng lần chạy nằm trong
[docs/test-campaign.md](../test-campaign.md), mục "Self-healing round".

## 1. Đã làm gì

- Build thật khoảng 35 module trên server riêng (port 8091, dữ liệu nháp), không đụng `var/` của bạn.
  - Module mới: Digital twin, Bayesian optimization, PINN heat, PCA, decision trees, k-means, SEIR, Gaussian process, logistic regression, Fourier, Monte Carlo, Enzyme kinetics, SIR, gradient descent, Kalman, con lắc tắt dần, heat equation, MCMC, Bayesian linear regression.
  - Thêm feature vào module có sẵn: SINDy + smoothing, PCA + noise, ZECC (upload zip), SIR + vaccination.
- Mỗi lỗi bắt được đều thành bản sửa platform hoặc luật trong skill, kèm test hồi quy.
  - Có 32 commit trên `main`, chưa push (tính cả phần làm thêm sáng nay, mục 2b).
  - Bộ test có 187 test; toàn bộ đã pass ít nhất hai lần liên tiếp sau mỗi thay đổi.
- Làm thí nghiệm bạn yêu cầu: cùng chủ đề Lotka-Volterra, so (A) module đơn giản rồi thêm feature với (B) module phức tạp ngay từ đầu.

| Cách | Kết quả | Chi phí |
| --- | --- | --- |
| A1: module đơn giản | build được, 20 test, 3 tab | $0.13 |
| A2: thêm 3 feature vào A1 (bootstrap CI, phase plane, forecast có dải bất định) | build được, 46 test, 5 tab | $0.15 |
| B: tất cả trong một prompt, code cũ | thất bại: test bootstrap timeout, sau đó một test coverage dùng một seed | $0.29 |
| B tiếp tục sau khi sửa | hỏi đúng câu về tiêu chí, chấp nhận xong thì build được; vòng visual còn tự căn giữa app | $0.34 cả run |
| B2: tất cả trong một prompt, code mới | build được ngay, 20 phút, chỉ 2 vòng sửa | $0.16 |

**Kết luận:** sau các bản sửa, một prompt phức tạp build được và còn rẻ hơn đi từng bước. B thất bại lúc đầu không do
model. Nó thất bại vì platform không cho Builder thấy timeout tốn thời gian ở dòng nào, và câu hỏi về tiêu chí không
bao giờ được hỏi.

## 2. Đã cải thiện gì

**Agents tự xử lý, không cần bạn:**

- **Lỗi bị giấu trong giao diện:**
  - Một handler bắt exception rồi in vào status Div, nên test chỉ thấy "None". Giờ lúc chạy check có một hook in lỗi đó cùng traceback ra, và Builder sửa đúng chỗ.
  - Output in ra trong lúc test chạy không còn làm mất kết quả của test đó.
- **Vòng tự sửa:**
  - Nhớ những chẩn đoán đã thử để không lặp lại.
  - Một nguyên nhân mới cho cùng một lỗi được thêm một vòng, tối đa sáu vòng.
  - Timeout báo cả dòng code đang chạy lúc bị dừng.
- **Không còn UI "retry" hay "start over":** mọi thẻ lỗi chỉ còn "Keep going" hoặc "Keep going with a hint", tiếp từ đúng chỗ dừng và giữ nguyên file. Mỗi run tự tiếp tục tối đa 4 lần.
- **Layout (theo yêu cầu của bạn):**
  - App được căn giữa và trải hết bề ngang (tối đa 1440 px); plot thời gian dài đủ cho cả quỹ đạo.
  - Trình duyệt đo bề rộng từng plot và độ lệch tâm. App bị bóp hẹp hoặc lệch thì được sửa rồi đo lại, và Designer xem lại sau mỗi lần sửa.
- **QA bớt khắt khe sai:**
  - Test đã pass thì được tính là bằng chứng.
  - Lỗi nhỏ không làm đổi verdict.
  - Test đặt tên theo case hoặc docstring vẫn được gắn đúng với tiêu chí.
- **Sửa trong đêm nay:**
  - Một bản sửa giao diện làm app trắng trong trình duyệt (MCMC: "invalid color array") giờ được tự hoàn tác về bản còn vẽ được.
  - Designer không còn đòi sửa chữ tiếng Việt trên nút chọn file, vì đó là chữ của trình duyệt theo ngôn ngữ máy, code module không đổi được.
- **Lỗi đọc JSON:** một dấu `}` thừa ở cuối câu trả lời của Researcher không còn làm hỏng bước đó.
- **Lỗi lâu nay của bộ test:** request gửi ngay lúc run vừa xong từng bị từ chối, nên test thỉnh thoảng fail. Đã sửa.

**Kết quả:**

- Hầu hết module build được từ một prompt mà bạn không phải làm gì, ngoài duyệt plan và trả lời câu hỏi chuyên môn.
- Mỗi module tốn khoảng $0.10 đến $0.22.

## 2b. Làm thêm sáng 16/12 (sau khi bạn bảo xử lý nốt)

- **Màu đọc từ cột số làm app trắng:** module MCMC trắng vì `scatter(..., color="density")` lấy màu từ một cột số.
  BokehJS chỉ báo "invalid color array", không nói plot nào, cột nào, nên ba lần sửa giao diện đều đoán sai file.
  Giờ lúc load app, platform tự phát hiện và fail check với thông báo nêu đúng plot, thuộc tính, cột, kèm cách sửa
  (`linear_cmap`).
  - **Đã chứng minh trên run thật:** thêm slider burn-in vào MCMC ($0.12). Check bắt được lỗi cũ, Builder tự sửa,
    app vẽ lại được, không còn lỗi console, Designer không còn gì để sửa.
  - Run feature trước đó (so sánh hai chain, $0.09) cho thấy vấn đề: build "xong" nhưng app vẫn trắng.
- **Feature bị mất bản sao lưu:** bản sửa giao diện và vòng viết test bù từng xoá snapshot của feature, nên nếu feature
  bị hoàn tác sau đó thì chỉ hoàn tác được một phần. Giờ mỗi bước có snapshot riêng; test hồi quy fail với code cũ và
  pass với code mới.
- **Prompt budget của Builder:** 2.191 xuống 2.154 token (bỏ luật trùng lặp). Sửa luôn một luật mâu thuẫn: skill bảo
  đặt tên test theo tiêu chí, còn prompt bảo theo case. Giờ là tên theo case, ID tiêu chí ghi trong docstring.

## 3. Còn cần hoàn thành

- **Bạn quyết định:**
  - Push 32 commit lên GitHub (GitHub vẫn đang ở `2b08529`).
  - Session frontend có một commit sửa chữ trên thẻ lỗi (giờ là `6025a13` trên `ui-redesign`) chờ merge vào `main`.
    Từ đó `main` đã có thêm 4 commit, nên nhánh cần rebase lại (hoặc merge bằng merge commit). Tôi chỉ merge khi bạn đồng ý trực tiếp ở session này.
- **Restart server của bạn (port 8080)** để nó chạy code backend mới.
- **Chưa chứng minh trên run thật:** cơ chế hoàn tác bản sửa giao diện làm hỏng app, và bộ lọc chữ của nút chọn file,
  mới có test hồi quy (hai run sáng nay không gặp lại tình huống đó).
- **Prompt budget:** Builder còn 46 token trống (2.154 / 2.200), Researcher còn 19 (2.181). Thêm luật nữa thì phải rút gọn tiếp.
- **Vẫn là việc của developer theo thiết kế:**
  - duyệt plan;
  - trả lời câu hỏi về tiêu chí, khi Builder cho rằng một ngưỡng không đạt được;
  - kiểm tra thủ công, như đọc chữ trên trang.
- **Nên làm tiếp:**
  - Vòng visual hiện tối đa hai lần sửa. Designer đôi khi để lại một lỗi nhỏ, ví dụ bốn khoảng tin cậy trên một trục; luật mới trong plot-design có lẽ đã đủ, nhưng nên xem lại.

## 4. API usage (cập nhật 16/12, 09:35 EST)

| | Số tiền |
| --- | --- |
| Tổng từ đầu dự án | **$7.03** (979 lần gọi) |
| Đợt self-healing này | **$5.70 / $10** (sáng nay thêm $0.21) |
| Theo model, tổng | Sonnet $3.27, Haiku $3.75 |

## 5. Prompt mới, chưa test lần nào

Dùng nguyên văn trong UI để thử:

> Teach the logistic map and chaos: a bifurcation diagram over r, the Lyapunov exponent across r (negative where the
> orbit settles, positive where it is chaotic), recovering r from a noisy time series, and a forecast horizon tab that
> starts two orbits a tiny distance apart and shows how fast they separate.

Chủ đề này chưa build lần nào. Nó thử những thứ mới: plot hàng nghìn điểm (bifurcation), một đại lượng đổi dấu
(Lyapunov), ước lượng tham số của hệ hỗn loạn, và một tab so sánh hai quỹ đạo theo thời gian. Plot thời gian cần trải
đủ rộng, nên prompt này cũng kiểm tra luôn quy tắc layout mới.
