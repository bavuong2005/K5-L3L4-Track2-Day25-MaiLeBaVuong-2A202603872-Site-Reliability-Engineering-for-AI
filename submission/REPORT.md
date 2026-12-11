# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên: **Mai Lê Bá Vương** · MSSV: **2A202603872**.
Repo: https://github.com/bavuong2005/K5-L3L4-Track2-Day25-MaiLeBaVuong-2A202603872-Site-Reliability-Engineering-for-AI

Máy đo: Windows build 26300, AMD64; Intel64 Family 6 Model 154 Stepping 3 (GenuineIntel), 20 CPU logic; Python 3.11.9. Không truy xuất được số lõi vật lý nên không suy đoán. Mock provider chạy localhost, Python stdlib, seed 25. SLO giữ nguyên TTFT p95 ≤ 800 ms và availability ≥ 99% trong 30 ngày. Các phép đo ngắn dưới đây kiểm tra hành vi, không chứng minh availability thực tế 30 ngày.

## Phần A: SLI, SLO và baseline

**A1.** SLI latency là p95 TTFT của request thành công, đo từ gateway nhận request đến token đầu; availability là số HTTP 200 chia tổng request, bao gồm request bị admission control từ chối. SLO là mục tiêu cho SLI; SLA là cam kết hợp đồng kèm hậu quả khi vi phạm. TPOT đo thời gian giữa token sau token đầu, phản ánh tốc độ đọc câu trả lời; TTFT phản ánh thời gian người dùng chờ phản hồi. Gộp hai chỉ số sẽ che mất tình trạng xếp hàng hoặc decode chậm. Gateway cộng cả retry, backoff và queue vào TTFT.

`results/baseline.json`: 137 request, 136 HTTP 200 và 1 HTTP 429; success_rate = good_rate = 0.9927, p95 TTFT = 188 ms, TPOT p95 = 8.58 ms, meets_slo = true. good_rate đếm request vừa thành công vừa TTFT ≤ 800 ms; fail fast không được tính là good dù trả lỗi nhanh. Baseline starter trong `results/before/baseline.json` đạt 137/137; policy mới có đánh đổi admission control, không cải thiện mọi chỉ số.

**A2.** Đọc `results/baseline.requests.jsonl`, lấy `ttft_ms` của 136 dòng status = 200, sắp tăng rồi chọn chỉ số zero-based `min(n-1, int(0.95*n)) = 129`: kết quả **188 ms**, trùng `results/baseline.json`. Đây là quy ước của gateway; nearest-rank hoặc nội suy có thể cho giá trị khác. Không gán TTFT bằng 0 cho lỗi. Span ghi `open-telemetry/semantic-conventions-genai v0.1.0`; đây là phiên bản Development được lab ghim, không coi tên thuộc tính là chuẩn ổn định vĩnh viễn.

**A3.** 30 × 24 × 60 = 43,200 phút; budget 1% tương đương 432 phút. Nếu tải đều 300 req/phút: tổng 12,960,000 request, budget **129,600 request lỗi**. Quy đổi ra thời gian giả định tải đều và lỗi toàn bộ trong khoảng downtime; với SLO theo request và tải ngày/đêm khác nhau phải dùng số request thực, không chỉ số phút.

## Phần B: Resilience dưới chaos

**B1.** Mỗi ô là success_rate / p95 TTFT (ms) / amplification. `—` nghĩa không có thành công để tính phân vị.

| Mốc | errors | outage | ratelimit |
|---|---|---|---|
| Starter | 0.7681 / 172.0 / 1.0 | 0.0 / — / 1.0 | 0.8519 / 172.0 / 1.0 |
| Retry + jitter | 0.942 / 203.0 / 1.232 | 0.0 / — / 2.0 | 0.8519 / 187.0 / 1.0 |
| Thêm breaker | 0.8986 / 203.0 / 1.174 | 0.0 / — / 0.174 | 0.8272 / 250.0 / 0.975 |
| Cuối: fallback + isolation | 1.0 / 187.0 / 1.29 | 1.0 / 94.0 / 1.174 | 0.8272 / 172.0 / 0.914 |

Các mốc `results/stages/retry/chaos.json` và `results/stages/breaker/chaos.json` dùng source policy cuối nhưng thay bucket/shedding bằng hook starter, tắt fallback; mốc retry còn dùng breaker starter. Cấu hình retry và timeout giữ như bản cuối. Mốc cuối thêm fallback cùng bucket/shedding; vì vậy không quy toàn bộ chênh lệch cuối cho riêng fallback. Policy tạm nằm ngoài repo, kết quả do `lab.py` sinh; mốc starter có sẵn được giữ nguyên. Không có số đo tách riêng từng thay đổi nhỏ của CONFIG.

Mốc breaker giảm tải outage từ 2.0× xuống 0.174× nhưng không tự cứu availability khi chưa có fallback; ở errors, success giảm từ 0.942 xuống 0.8986. Không coi breaker là cải thiện độc lập mọi SLI.

Bản cuối trong `results/chaos.json`: errors có 89 provider calls/69 client request (1.29×), fallback_share 0.0725; outage có 81/69 (1.174×), fallback_share 1.0. Breaker hạn chế gọi model chết, fallback cứu request. Hai trường hợp đạt ngưỡng success và amplification của rubric. `max_attempts = 2` là hai lần mỗi model, nên tối đa bốn provider calls nếu thử cả hai model; ngân sách retry không phải hai lần cho toàn request.

**B2.** Retry 502/503/504 vì có thể là lỗi tạm thời; không retry 400/401/403 vì request/quyền không thay đổi. Retry các lỗi đó lãng phí tài nguyên và kéo dài TTFT. Backoff dùng full jitter, cửa sổ tăng từ 25 ms và cap 200 ms. Nếu hook nhận retry-after, delay ≥ retry-after cộng jitter, không cắt thấp hơn chỉ dẫn provider. Chính sách hiện tại không retry 429 trong cùng model để tránh chờ refill vượt SLO. Gateway vẫn tự thử fallback sau status không retryable, kể cả 429 và lỗi không sửa được bằng retry; đây là giới hạn của control flow frozen.

Breaker mở sau ba thất bại liên tiếp; sau hai giây cho một probe ở half-open; probe thành công đóng, thất bại mở lại. Lock bảo vệ state. Gateway chỉ gọi allow trước vòng retry, nên một probe request có thể tạo hai attempt; đây không phải hai probe request đồng thời. Callback chỉ mang boolean thành công, không có status hoặc generation: breaker không phân biệt 429 với 503, và không bảo đảm nhận diện mọi completion cũ. Timeout 0.6 s là timeout socket cho một thao tác chờ, không phải deadline toàn request; nhiều attempt vẫn có thể vượt SLO.

**B3.** `results/before/chaos.json` ratelimit: success/good 0.8519, p95 172 ms. `results/chaos.json`: success/good 0.8272, p95 172 ms, 67 HTTP 200, 4 HTTP 429, 10 HTTP 503, amplification 0.914. Đây là suy giảm availability, không tuyên bố ratelimit đã được giải quyết. Breaker nhận 429 như failure; fallback dùng chung quota API key nên không tạo quota mới. Chờ retry-after ≥ 1 s có thể tăng xác suất thành công nhưng riêng thời gian chờ đã vượt 800 ms. Lựa chọn ở đây ưu tiên hạn chế amplification và TTFT của request thành công, chấp nhận từ chối; production cần deadline tổng, retry budget, phân loại lỗi quota và admission theo token.

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Bucket độc lập theo tenant, nạp 8 request/s, burst 24 request; mỗi lần allow tiêu một token dưới lock. Đo baseline có mean total time khoảng 400.86 ms từ `results/baseline.requests.jsonl`; sáu slots cho capacity gần 6/0.40086 ≈ 14.97 req/s. Chia đều cứng 14.97/3 ≈ 4.99 req/s sẽ dễ bóp tải baseline một tenant 8 req/s. Tôi chọn quota mềm 8 với burst ba giây và dùng cap inflight toàn cục để xử lý tổng tải. Tổng quota ba tenant có thể vượt capacity; đây không phải đặt trước tài nguyên hoặc bảo đảm fairness tuyệt đối. Burst hấp thụ dồn cụm Poisson nhưng không cứu mọi cụm: baseline vẫn có một 429.

**C2.** `results/before/fairness.json` → `results/fairness.json`:

| Tenant | good_rate trước → sau | p95 TTFT trước → sau (ms) | HTTP 200 / 429 / 503 sau |
|---|---|---|---|
| shop | 0.1111 → 0.9444 | 9938 → 344 | 34 / 0 / 2 |
| noisy | 0.0623 → 0.2918 | 9938 → 469 | 89 / 202 / 14 |

Từ chối sớm giảm số request tranh sáu decode slots; request được nhận ít xếp hàng hơn. `max_inflight = 12` cho khoảng một lượt chờ sau sáu request phục vụ, nhưng kiểm tra và tăng inflight trong gateway không nguyên tử nên không phải hard cap chính xác. Khi recent p95 > 800 ms, giảm ngưỡng về sáu; khi inflight hạ vẫn cho request mới vào để cửa sổ latency cũ không gây khóa phục hồi. Hai lỗi 503 của shop cho thấy isolation chưa hoàn hảo; đạt ngưỡng bài tập 90% không có nghĩa đạt SLO 99% dưới noisy load.

**C3.** Ba gateway replica có bucket riêng có thể cho một tenant dùng gần ba lần quota và ba lần burst khi phân tán request. Production cần quota chung nguyên tử, chẳng hạn Redis + Lua, TTL, đồng hồ phù hợp và xử lý khi Redis lỗi; hoặc chia quota rõ giữa replica. Hạn mức nên tính input/output tokens (TPM), kèm giới hạn request và concurrency, vì prompt dài và output dài chiếm tài nguyên rất khác nhau. Không đồng nhất quota theo request với quota token của provider.

## Phần D: Capacity, đầu gối, Little's law

**D1.** Dữ liệu `results/before/ramp.csv` và `results/ramp.csv`:

| Offered req/s | Goodput starter | Goodput cuối | p95 cuối (ms) |
|---|---|---|---|
| 4 | 3.50 | 3.50 | 172 |
| 8 | 6.33 | 6.33 | 187 |
| 12 | 11.83 | 11.83 | 375 |
| 16 | 17.33 | 16.67 | 469 |
| 20 | 7.33 | 16.33 | 484 |
| 24 | 8.17 | 16.83 | 515 |
| 28 | 3.00 | 16.67 | 516 |

`first_step_below_slo_rps` từ 20 ở starter xuống 16 ở policy cuối (`results/before/ramp_meta.json`, `results/ramp_meta.json`): admission control làm mất availability sớm hơn. Knee này theo good_rate < 0.99, không chỉ là điểm latency vượt 800 ms. Đổi lại goodput không sụp: 16.67/16.83 = **99.05%**, vượt yêu cầu 80%; p95 của request thành công vẫn thấp. Không tuyên bố cap12 tăng capacity vật lý của provider.

**D2.** Little: L = λW trong trạng thái ổn định, dùng cùng ranh giới hệ thống. Lấy W ≈ 0.40086 s của request baseline, λmax ≈ 14.97 req/s cho sáu slots. Đây là ước lượng vì total_ms gồm cả gateway, queue và mạng; để suy ra slot capacity chính xác cần thời gian giữ slot. Max goodput thực đo 16.83 req/s khác ước lượng: ramp chỉ sáu giây, Poisson có số arrival lệch offered, và harness đợi request hoàn tất sau cửa sổ nhưng vẫn chia số good cho sáu giây. Vì vậy không dùng số đỉnh này như throughput ổn định đã xác thực. Open-loop tạo arrival độc lập response time; closed-loop sẽ tự giảm tải khi chậm và dễ che coordinated omission.

**D3.** Với 30% headroom và capacity ước lượng 14.97 req/s/replica provider: ceil(60/(0.7×14.97)) = sáu replica phục vụ, thêm một N+1 thành **bảy replica provider**; khi mất một còn khoảng 62.87 req/s ở mức sử dụng 70%. Giả định slot/prompt/output như baseline, quota provider đủ và tải cân bằng. Cần đo dài hơn để kiểm chứng p95 ở 60 req/s, lỗi và mất replica. Gateway không tăng decode slots: đề xuất tối thiểu hai replica cho HA, nhưng không suy ra số gateway đủ throughput từ phép đo provider; benchmark riêng CPU, socket, inflight rồi chọn số replica. Quota phải được phối hợp như C3.

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Burn rate = error_ratio/(1−0.99). Rule chỉ bắn khi cả cửa sổ dài lẫn ngắn vượt ngưỡng (strict >). Với tải đều, phần budget 30 ngày tiêu trong cửa sổ dài là burn×window/43,200: fast-budget 14.4×60 = **2%**; sustained-budget 6×360 = **5%**; chronic-budget 1×4320 = **10%**. Cửa sổ dài lọc nhiễu, ngắn giúp ngừng cảnh báo sau phục hồi. Cửa sổ ngắn tương ứng 5, 30, 360 phút. Các tỷ lệ này là quy đổi lý thuyết, không thay số budget đo theo lưu lượng ngày/đêm.

`results/alerts.json`: fast_burn page trễ 34 phút, slow_burn trễ 273 phút, chronic ticket trễ 2200 phút và không page; blip không page, noise_pages = 0. Budget consumed tương ứng 4.66%, 2.40%, 19.13%, blip 0.29%. Các số này do harness tính lỗi vượt background, chia budget tổng request 30 ngày. Không dùng các tỷ lệ xấp xỉ trong playbook thay cho kết quả. Rule bắt đúng loại nhưng slow page chậm khoảng 4.55 giờ là hạn chế cần cân nhắc trước production; kết quả một replay seed25 không chứng minh bộ alert luôn chính xác.

**E2. Runbook page nhanh.**

1. On-call xác nhận page, ghi thời điểm, rule, cửa sổ và burn; đối chiếu availability, good_rate, p95 TTFT/TPOT theo tenant và model. Kiểm tra cả số request và tỷ lệ lỗi để tránh kết luận từ mẫu nhỏ.
2. Truy log JSON qua `correlation_id`; nhóm `status`, `reason`, `model`, `fallback`, `attempts`, `ttft_ms`, `total_ms`, `tenant`, `input_tokens`, `output_tokens`. So provider_calls/requests để phát hiện retry amplification. Không log prompt hay dữ liệu khách hàng.
3. Kiểm tra provider health/quota: 503 tập trung main-large gợi ý outage; 429 và provider retry-after gợi ý quota. Header retry-after không có trong log gateway hiện tại, cần xem phản hồi provider. Không coi model=null là bằng chứng không có provider call.
4. Nếu model chính lỗi, kiểm tra breaker và fallback; giảm retry không hiệu quả, xác minh fallback đủ slot và chất lượng cho nghiệp vụ. State breaker/inflight không được export đầy đủ vào log, cần instrument production; không bịa dashboard có sẵn trong lab.
5. Nếu noisy tenant gây queue, siết quota tenant đó và admission có kiểm soát; theo dõi 429/503 và shop good_rate. Không retry ngay load-shed response từ client. Với quota chung provider, xin tăng quota hoặc giảm token/load; đổi model cùng API key không tạo quota mới.
6. Nếu thiếu capacity kéo dài, cân bằng/scale provider, giữ headroom; kiểm tra rollback thay đổi gần nhất. Dùng readiness để rút replica draining khỏi traffic; liveness chỉ phản ánh process sống, không chứng minh provider sẵn sàng.
7. Escalate SRE lead và provider owner ngay khi fallback cũng lỗi, mất dữ liệu/chức năng quan trọng, hoặc sau 15 phút mitigation không giảm burn. Owner nghiệp vụ đánh giá fallback và mức giảm chức năng; ghi mọi hành động, thời điểm, kết quả.
8. Đóng incident khi provider ổn định, lỗi về nền và cả hai cửa sổ của page xuống dưới ngưỡng, backlog hết, TTFT trong SLO; tiếp tục quan sát ít nhất 30 phút, phục hồi quota từng bước và kiểm tra không tái phát. Nếu long window còn giữ lỗi cũ, chuyển trạng thái monitoring, không đóng chỉ vì short window hết lỗi.

**E3. Postmortem fast_burn (mô phỏng, không đổ lỗi).**

Tóm tắt: sự cố replay từ phút 7800 đến trước 7860, tỷ lệ lỗi cấu hình 25%; page đầu ở phút 7834. `results/alerts.json` ghi budget_consumed = 0.0466, tức **4.66% budget 30 ngày**, không phải 4.66% mọi request. Đây là dữ liệu tổng hợp; không gán số khách hàng thật hoặc doanh thu thiệt hại.

Timeline: 7800 bắt đầu lỗi; 7834 rule page vượt cả hai cửa sổ; 7860 kết thúc fault injection sau 60 phút. Không có bằng chứng về phản ứng người trực hoặc hành động sửa chữa, nên không coi thời điểm 7860 là kết quả mitigation. Thời điểm alert tự tắt không được xuất trong report, chưa xác định.

Nguyên nhân gốc giả định: suy giảm provider sau một thay đổi vận hành; replay chỉ cung cấp error ratio, không xác nhận deploy hay thành phần thực gây lỗi. Yếu tố góp phần: long window phải tích lũy đủ lỗi, tạo độ trễ 34 phút. Điều làm tốt: bộ rule phát hiện fast/slow burn và không page blip/chronic hoặc spike nền trong replay. Cần cải thiện: giảm thời gian phát hiện nếu nghiệp vụ cần, kiểm tra nhiều kiểu tải/seed và bổ sung telemetry breaker/quota.

Action items: (1) SRE owner: trong hai ngày, đo alert trên nhiều replay và ghi detection/noise trade-off; (2) Gateway owner: trong một tuần, bổ sung metric breaker state, inflight và deadline/retry budget, không log dữ liệu khách hàng; (3) Provider owner: trong một tuần, diễn tập fallback và quota chung, xác minh năng lực khi primary lỗi; (4) On-call lead: trước ca trực kế tiếp, review runbook, xác định escalation và diễn tập phục hồi. Các mốc là đề xuất sau mô phỏng, không ghi nhận đã hoàn thành.

## Ghi chú dùng AI

Bài lab có sử dụng Codex để giải thích quy trình và cơ chế SRE, hỗ trợ triển khai `policy.py`, thiết kế luật `alerts.json`, chạy phép đo và chỉnh cấu trúc, câu chữ báo cáo. Code đã được rà soát về việc chỉ dùng stdlib, giữ nguyên chữ ký hook và phản ứng theo tín hiệu gateway thay vì nhận diện kịch bản; các kiểm tra độc lập về token bucket, circuit breaker, backoff và shedding đều đạt. Số liệu được đối chiếu trực tiếp với JSON/CSV trong `results/`, p95 được tính lại từ log baseline, toàn bộ `python lab.py all` chạy thành công và `python -m labkit` trả exit code 0; không chỉnh tay kết quả hoặc nới SLO. Các file frozen được khôi phục đúng byte LF gốc từ Git để khớp checksum, không đổi logic; hai smoke test còn fail do kỳ vọng hành vi starter, đã nêu rõ thay vì sửa test để che khác biệt. Không sử dụng API key/token thật hay dữ liệu khách hàng trong quá trình hỗ trợ; người nộp bài chịu trách nhiệm rà soát lại toàn bộ code, số liệu và lập luận trước khi nộp.
