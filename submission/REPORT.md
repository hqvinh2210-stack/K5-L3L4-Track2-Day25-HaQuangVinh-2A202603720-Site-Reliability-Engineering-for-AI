# Báo cáo Day 25 · SRE cho dịch vụ LLM

**Họ tên** Hà Quang Vinh · **MSSV** 2A202603720

**Máy đo** Intel Core i7-8550U, 4 lõi vật lý và 8 luồng, Windows build 19045, Python 3.11.15.

## Phần A · SLI, SLO và baseline

**A1.** SLI khả dụng là tỷ lệ request có status 200 trên tổng số request gửi đến gateway. SLI độ trễ theo dõi p95 TTFT của request thành công. TTFT đo từ lúc gateway nhận request đến token đầu tiên, bao gồm chờ slot, prefill và thời gian chờ retry nếu có. TPOT đo khoảng cách trung bình giữa các token sau token đầu. Người dùng có thể bắt đầu đọc sớm dù phản hồi dài vẫn mất thời gian để hoàn tất. Theo dõi thêm `good_rate` trên toàn bộ request để tỷ lệ lỗi tăng không bị che bởi việc p95 chỉ tính trên các request thành công.

**A2.** Đọc log request dạng JSONL, giữ các dòng status 200 có TTFT, sắp tăng dần và lấy phần tử ở chỉ số từ 0 là `min(n - 1, floor(0.95 * n))`, theo quy ước của harness. Cả hai lượt có 137 mẫu, nên lấy chỉ số 130. Từ `results/before/baseline.requests.jsonl` tính được 187 ms, khớp `results/before/baseline.json`. Từ `results/baseline.requests.jsonl` tính được 188 ms, khớp `results/baseline.json`. Cả hai lượt có p95 TPOT 9,10 ms và 137/137 request thành công. Đây là phép đo ngắn dưới tải baseline. SLO khả dụng được đánh giá trên cửa sổ 30 ngày.

**A3.** Budget khả dụng là 1% trong 30 ngày. 30 × 24 × 60 × 0,01 = 432 phút tương đương mất khả dụng hoàn toàn nếu lưu lượng đều. Ở 300 request/phút, budget là 129.600 request lỗi. Khi lưu lượng biến thiên, tính budget theo tổng request của cửa sổ.

## Phần B · Resilience dưới chaos

**B1.** Mỗi ô ghi tỷ lệ thành công / p95 TTFT (ms) / số lần gọi provider trên mỗi request. Dấu gạch chỉ trường hợp không có request thành công để tính TTFT.

| Thay đổi tích lũy và tệp đo | `errors` | `outage` | `ratelimit` |
|---|---:|---:|---:|
| Starter · `results/before/chaos.json` | 76,81% / 172 / 1,000× | 0% / — / 1,000× | 85,19% / 266 / 1,000× |
| Chọn status retry · `results/b1-chaos/chaos.json` | 76,81% / 172 / 1,000× | 0% / — / 1,000× | 85,19% / 203 / 1,000× |
| Thêm backoff · `results/b2-chaos/chaos.json` | 76,81% / 172 / 1,000× | 0% / — / 1,000× | 85,19% / 188 / 1,000× |
| Bật breaker · `results/b3-chaos/chaos.json` | 76,81% / 172 / 1,000× | 0% / — / 0,130× | 85,19% / 187 / 1,000× |
| Hai lần gọi/model, timeout 1,2 giây · `results/b4-chaos/chaos.json` | 94,20% / 203 / 1,232× | 0% / — / 0,174× | 85,19% / 172 / 1,000× |
| Bật fallback · `results/b5-chaos/chaos.json` | 100% / 187 / 1,290× | 100% / 125 / 1,203× | 85,19% / 172 / 1,074× |
| Policy cuối · `results/chaos.json` | 100% / 172 / 1,290× | 100% / 125 / 1,174× | 85,19% / 187 / 1,099× |

Hai lượt đầu sau starter vẫn chỉ gọi mỗi model một lần, nên các hook chọn status và backoff chưa làm phát sinh retry. p95 dao động giữa các lượt do lập lịch thực tế trên máy. Breaker một mình giảm số lượt gọi khi outage nhưng chưa khôi phục thành công. Fallback phục vụ toàn bộ request thành công trong outage của lượt cuối (`fallback_share=1.0`, `results/chaos.json`).

**B2.** Retry tối đa một lần mỗi model với 502, 503 và 504. Đây là tín hiệu lỗi upstream có thể qua nhanh. Backoff mũ thêm full jitter từ 0 đến 40 ms cho lần retry đầu, với trần jitter 200 ms. Nếu hook nhận `retry-after` thì lấy đó làm thời gian chờ tối thiểu trước khi cộng jitter. 400/401 đòi sửa request hoặc thông tin xác thực. Retry chúng sẽ tốn thêm lượt gọi. 504 có thể xảy ra sau khi upstream đã xử lý một phần. Lab chỉ mô phỏng sinh văn bản. Tác vụ production có hiệu ứng phụ cần idempotency key và chính sách xử lý timeout riêng.

Sau bốn kết quả provider thất bại liên tiếp, breaker mở trong 2 giây. Hết thời gian này, nó cho một request vào thăm dò. Kết quả đầu tiên của probe quyết định đóng hoặc mở lại breaker. Gateway kiểm tra breaker một lần mỗi model, nên một vòng retry đã bắt đầu vẫn có thể tiếp tục khi breaker vừa mở. Timeout 1,2 giây trên mỗi lần gọi giới hạn thời gian giữ kết nối so với bản khởi đầu. Nó vẫn có thể vượt TTFT mục tiêu và không phải deadline toàn request. Fallback chuyển sang model nhỏ, kết quả cần theo dõi thêm bằng `fallback_share` vì chất lượng có thể giảm.

**B3.** Với cùng policy và bật thêm retry 429, `results/retry-429/chaos.json` ghi 85,19% thành công, 76,54% tốt, p95 1.172 ms và amplification 1,136× trong `ratelimit`. Lượt cuối bỏ retry 429 có tỷ lệ thành công vẫn 85,19%, tỷ lệ tốt 85,19%, p95 187 ms và amplification 1,099× (`results/chaos.json`). Provider chia sẻ bucket theo key giữa hai model, nên fallback vẫn chịu cùng quota. Riêng thời gian chờ tối thiểu một giây của mock đã vượt mục tiêu 800 ms. Policy cuối ưu tiên trả lỗi sớm với 429. Hook quyết định retry chỉ nhận status, nên chưa thể chọn retry theo ngân sách thời gian còn lại của từng request.

## Phần C · Công bằng giữa tenant và load shedding

**C1.** Cấu hình bucket là 10 request/giây cho mỗi tenant với burst 11. Tốc độ hồi token nằm dưới năng lực một mình của model chính đo ở phần D. Mức burst chứa các cụm request ngắn trong baseline 8 req/s. Với traffic hỗn hợp, bucket giảm tải liên tục của `noisy` và giới hạn 12 in-flight trên toàn gateway chặn phần tải cộng dồn. Mức 12 tương ứng với 6 slot chính và khoảng một lượt phục vụ đang chờ. Đây là ngưỡng theo tín hiệu in-flight tại lúc kiểm tra, vì gateway đọc tín hiệu và tăng bộ đếm trong hai lần khóa riêng.

**C2.** Trong `results/before/fairness.json`, `shop` có 11,11% request tốt và p95 9.953 ms. `noisy` có 4,92% request tốt và p95 9.907 ms. Với quota tenant và shedding, `shop` lên 97,22% tốt, p95 còn 360 ms. `noisy` lên 34,10% tốt, p95 còn 391 ms. Lượt cuối ghi 7 lượt shedding 503 và 195 lượt giới hạn tenant 429, đều xảy ra trước khi gọi provider (`results/fairness.json`, `results/fairness.requests.jsonl`). Quota theo tenant làm phần lớn công việc cô lập. Lượt chỉ bật bucket vẫn cho `shop` 100% request tốt nhưng p95 là 734 ms và `noisy` có 34,75% request tốt (`results/bucket-only/fairness.json`). Trong lượt thử này, shedding đánh đổi một phản hồi 503 của `shop` để giảm phần đuôi TTFT của các request được phục vụ.

**C3.** Ba gateway với bucket riêng có thể cấp gấp ba quota nếu tenant phân tán đều. Dùng Redis và Lua để đọc số dư, nạp token và trừ quota trong cùng thao tác nguyên tử theo tenant. Bản production cần định giá theo input token và dự trù output token, sau đó đối soát với lượng token thực tế khi stream kết thúc. Nếu giới hạn nhiều chiều, cần kiểm tra cả quota tenant lẫn quota upstream trước khi gửi.

## Phần D · Capacity, đầu gối và định luật Little

**D1.** Ramp phát tải open-loop theo lịch đến Poisson. Các request mới vẫn đến khi request trước chậm, nên phép đo thể hiện hàng đợi khi quá tải. Goodput chỉ đếm request 200 có TTFT ≤ 800 ms.

| Offered (req/s) | Goodput starter (req/s) | Goodput cuối (req/s) | p95 TTFT cuối (ms) |
|---:|---:|---:|---:|
| 4 | 3,50 | 3,50 | 172 |
| 8 | 6,33 | 6,33 | 203 |
| 12 | 11,83 | 11,83 | 390 |
| 16 | 15,67 | 16,17 | 516 |
| 20 | 6,50 | 16,17 | 515 |
| 24 | 6,83 | 16,00 | 516 |
| 28 | 3,17 | 16,50 | 532 |

Nguồn là `results/before/ramp.csv` và `results/ramp.csv`. Ở cả hai lượt, 16 req/s là bậc đầu có `good_rate` dưới 99%, theo `first_step_below_slo_rps` trong hai tệp `ramp_meta.json`. Từ bậc này trở lên, starter mất goodput khi đuôi TTFT kéo dài. Policy cuối giữ goodput quanh 16 req/s, dù ngày càng từ chối nhiều request. Tại 28 req/s, goodput cuối là 16,50 req/s, bằng 100% đỉnh đo được của lượt cuối. `good_rate` tại bậc đó chỉ đạt 55,93%.

**D2.** `main-large` có 6 slot. Lấy trung bình `total_ms` từ 137 request baseline thành công trong `results/before/baseline.requests.jsonl` được 412,18 ms, dùng làm xấp xỉ thời gian chiếm slot ở tải nhẹ. Theo Little, khi 6 slot bận, thông lượng xấp xỉ 6 / 0,41218 = 14,56 req/s, gần mức bão hòa đo trong ramp. `total_ms` có cả chi phí gateway và thời gian xếp hàng nếu có. Mỗi bậc ramp cũng chỉ phát request trong 6 giây và đợi phần đuôi xử lý xong. Hai điểm này giải thích vì sao ước lượng và goodput đỉnh 15,67 hay 16,50 req/s trong `ramp_meta.json` không nhất thiết trùng nhau.

**D3.** Lấy 12 req/s mỗi provider làm mức thiết kế ban đầu vì đây là bậc cao nhất còn 100% `good_rate` trong `results/ramp.csv`. Cần ít nhất ⌈60/12⌉ = 5 replica provider nếu chia tải đều, quota upstream tăng tương ứng và phân bố độ dài prompt/output giống lab. Với giả định ghép một gateway với một provider như trong stack lab, phép tính cho 5 gateway và 5 provider. Thêm một cặp để đủ nominal capacity khi mất một replica. Nếu scale hai tầng độc lập, cần benchmark riêng capacity gateway với stream thật và quota tenant dùng chung. Ramp 6 giây chưa đủ để xác nhận SLO trong 30 ngày.

## Phần E · Cảnh báo, runbook và postmortem

**E1.** Burn rate bằng tỷ lệ lỗi trong cửa sổ chia cho 1% budget của SLO. Cả cửa sổ dài và ngắn phải vượt ngưỡng. Với giả định lưu lượng đều, phần budget tiêu trong cửa sổ dài xấp xỉ burn rate × số phút cửa sổ / 43.200.

| Rule | Cửa sổ dài / ngắn | Ngưỡng | Budget ở ngưỡng |
|---|---:|---:|---:|
| `page-fast` | 60 / 5 phút | 14,4× | 2% |
| `page-slow` | 360 / 30 phút | 6× | 5% |
| `ticket-chronic` | 4.320 / 360 phút | 1× | 10% |

Cửa sổ dài cần đủ lỗi tích lũy mới phát tín hiệu. Cửa sổ ngắn xác nhận sự cố còn ảnh hưởng ở thời điểm đánh giá. Mức tiêu budget thực tế tính theo request, nên tỷ lệ ngày/đêm của replay làm số thực tế khác ước lượng theo thời gian. `results/alerts.json` ghi page cho `fast_burn` sau 34 phút và `slow_burn` sau 273 phút. `chronic` tạo ticket sau 2.200 phút và không page. `blip` không page, `noise_pages=0`.

**E2. Runbook cho `page-fast`**

1. Xác nhận page, ghi thời điểm bắt đầu và mở dashboard tỷ lệ lỗi, số request, p95 TTFT, goodput và số lần gọi upstream. Kiểm tra cả cửa sổ 5 và 60 phút. So theo tenant, model và thời điểm thay đổi cấu hình.
2. Lọc log theo `status`, `reason`, `tenant`, `model`, `fallback`, `attempts`, `ttft_ms` và `total_ms`. Dùng `correlation_id` để nối request với span. `reason=tenant_rate_limit` là 429 tại gateway. `reason=shed` là 503 trước khi gọi upstream. Đối chiếu lỗi provider với chỉ số của provider để phân biệt quota, outage và tải tăng.
3. Nếu primary lỗi, xác minh fallback còn khỏe và đủ công suất rồi chuyển traffic trong phạm vi đã kiểm thử. Nếu số lần gọi/request tăng, hạ mức retry. Nếu một tenant chiếm đa số lưu lượng, giảm quota của tenant đó và theo dõi `good_rate` của các tenant còn lại. Nếu quota upstream bị cắt, kiểm tra quota và phản hồi client theo thời gian chờ upstream còn hiệu lực.
4. Escalate cho chủ sở hữu provider nếu primary tiếp tục lỗi hoặc fallback không đủ capacity. Báo điều phối sự cố nếu nhiều tenant bị ảnh hưởng hoặc burn ngắn vẫn vượt ngưỡng sau giảm thiểu. Theo dõi lỗi, goodput và TTFT sau khi giảm thiểu. Đóng page khi cửa sổ ngắn ổn định dưới ngưỡng qua hai lần đánh giá liên tiếp và lượng traffic thành công đã phục hồi. Ghi thời điểm, cấu hình đã đổi và phần budget đã tiêu.

**E3. Postmortem mô phỏng cho `fast_burn`**

**Tóm tắt và tác động.** Replay đưa tỷ lệ lỗi thiết kế lên 25% trong 60 phút, tiêu 4,66% budget khả dụng 30 ngày sau khi trừ nền lỗi, theo `incidents.fast_burn` trong `results/alerts.json`. Phạm vi tenant cụ thể không được mô phỏng.

**Timeline.** Phút 7.800 bắt đầu đợt lỗi. Phút 7.834, lần đầu cả hai cửa sổ của page nhanh vượt ngưỡng. Phút 7.860, replay kết thúc đợt lỗi và trả tốc độ lỗi về nền. Replay không mô phỏng thao tác của người trực.

**Giả thuyết nguyên nhân.** Một đợt suy giảm ở model chính có thể làm tăng 503, và retry có thể khuếch đại tải nếu không được giới hạn. Đối chiếu status upstream, attempts và fallback theo model để kiểm chứng khi xảy ra trên hệ thống thật.

**Điều làm tốt.** Rule nhiều cửa sổ phát hiện đợt lỗi nhanh. Replay cho phép kiểm tra cùng cấu hình với đợt lỗi ngắn và tải ngày/đêm.

**Điều cần cải thiện.** Dashboard cần tách nguyên nhân gateway và provider, thể hiện riêng traffic dùng fallback. Sự cố replay chỉ mô phỏng tỷ lệ lỗi, nên giả thuyết về nguyên nhân cần kiểm chứng bằng log và span khi gặp sự cố thực.

| Hành động | Chủ sở hữu dự kiến | Điều kiện hoàn thành |
|---|---|---|
| Bổ sung dashboard theo tenant, model, attempts và reason | SRE trực gateway | Từ page phân biệt được lỗi upstream, quota và shedding. |
| Diễn tập chuyển fallback và kiểm tra chất lượng | Nhóm gateway và nhóm CSKH | Ghi nhận goodput, TTFT và chất lượng mẫu khi mất primary. |
| Chạy replay mỗi khi thay đổi rule | Nhóm SRE | Hai đợt nhanh và chậm có page, chronic có ticket, blip không page, noise pages bằng 0. |

## Ghi chú dùng AI

Dùng OpenAI Codex để đọc đề, xây dựng policy và rule, chạy harness trên máy đo, tính lại p95 từ log và soạn bản báo cáo. Đối chiếu số trong bảng với JSON/CSV sinh bởi harness và kiểm tra checksum của cấu hình dùng cho lượt đo cuối.
