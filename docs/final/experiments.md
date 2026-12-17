# MultiEdge-CVT — 正式消融實驗成果

## 實驗範圍與稽核

[返回 README](../../README.md) · [驗收紀錄](acceptance.md) · [部署指南](deployment.md)

56 次執行（16 + 16 + 12 + 12），皆為 S02 145–195 s 同一開發影片區間。c007 → c006/c009，每 Run 處理 1,502 Frames，917 次 Target Local Re-ID / match requests，21 個固定 GT opportunities。不是 56 段獨立影片，也不是留出測試。

四階段原 Summary 的 strict comparability gates 均通過；Stage 5.4 彙整工具重新計算每組統計與配對差異，核對 Summary SHA-256、manifest chain 與原始矩陣；已驗收工作站的 Stage 5.4 provenance 與 Stage 5.5a acceptance 一致確認 4/4 manifests 通過。此文件使用 Stage 5.4 同一組 summary hashes 的重算表格及圖表，未重新執行原始 tracking/GT 評估。

| 階段 | Runs | Matrix 檢查 |
|---|---:|---|
| 5.3a | 16 | 實體檔 SHA-256 通過 |
| 5.3b | 16 | 實體檔 SHA-256 通過（工作站紀錄） |
| 5.3c | 12 | 實體檔 SHA-256 通過 |
| 5.3d | 12 | 實體檔 SHA-256 通過（工作站紀錄） |

## 1. 攝影機選擇與預測式共享（5.3a）

A=Broadcast/Fixed；B=Active/Fixed；C2=Broadcast/Predictive v2；D2=Active/Predictive v2。各 4 次，正常網路、T2、Source reuse 與 Resource cache 均 ON。A 已含 runtime 最佳化，不是完全未最佳化系統。

| Case | Handoff | Source Re-ID | Body bytes | Wall s | GT first | GT any |
|---|---:|---:|---:|---:|---:|---:|
| A | 334 | 167 | 990,342 | 98.97 | 2 | 7 |
| B | 319 | 167 | 945,823 | 94.92 | 2 | 7 |
| C2 | 264 | 132 | 782,970 | 93.58 | 2 | 8 |
| D2 | 250 | 130 | 741,365 | 95.97 | 2 | 8 |

- A→B：Handoff 減少 4.49%；因已有群組重用，Source Re-ID 次數不變。
- A→C2：Handoff 減少 20.96%。
- A→D2：Handoff 減少 **25.15%**；Source Re-ID 減少 **22.16%**；HTTP body 減少 **25.14%**；wall time 減少 2.99%。D2 的平均 wall time 並未比 C2 更短。
- GT any 7/21→8/21，GT first 皆 2/21；未損失原先驗證正確的身份。

![5.3a](figures/01_selection_schedule.png)

## 2. Runtime 最佳化（5.3b）

固定 D2；各 4 次。P0=Auto/Reuse OFF/Cache OFF；P1=Auto/Reuse ON/Cache OFF；P2=Auto/Reuse ON/Cache ON；P3=T2/Reuse ON/Cache ON。正常網路；不是 A 的相同基準。

| Case | Source Re-ID | Resource fetches | Wall s | FPS | Host RPC P95 ms |
|---|---:|---:|---:|---:|---:|
| P0 | 250 | 500.00 | 122.45 | 12.27 | 158.54 |
| P1 | 130 | 500.00 | 115.41 | 13.02 | 112.33 |
| P2 | 130 | 394.50 | 115.01 | 13.06 | 112.74 |
| P3 | 130 | 383.25 | 85.54 | 17.64 | 48.80 |

- P0→P1：Source Re-ID 減少 **48.00%**。
- P1→P2：Resource fetches 減少 **21.10%**；wall time 僅減少 0.29%，無法宣稱明顯整體加速。
- P2→P3：wall time 減少 **25.65%**。
- P0→P3：wall time 減少 **30.16%**；Host RPC P95 減少 69.02%。Handoff 250、741,365 B、GT 2/21 first、8/21 any 不變。

![5.3b](figures/02_runtime.png)

## 3. 網路資源與自適應共享（5.3c）

固定 D2/T2、Source reuse ON、Resource cache OFF。僅 c007 egress 受限。U=頻寬未知；A=策略取得 configured cap，非即時估算可用頻寬。H=30 Mbps，L=2 Mbps，LD=2 Mbps+20 ms egress delay，皆 0% loss。各 2 次。

| Case | Float32 | Int8 | Body bytes | Peer RTT ms | Wall s | Matched requests |
|---|---:|---:|---:|---:|---:|---:|
| H_U | 250 | 0 | 741,365 | 4.09 | 82.19 | 313 |
| H_A | 250 | 0 | 741,365 | 4.14 | 82.08 | 313 |
| L_U | 250 | 0 | 741,365 | 18.80 | 87.42 | 313 |
| L_A | 0 | 250 | 236,561 | 9.13 | 84.32 | 312 |
| LD_U | 250 | 0 | 741,365 | 61.60 | 112.25 | 313 |
| LD_A | 0 | 250 | 236,561 | 52.86 | 109.39 | 312 |

- L_U→L_A 與 LD_U→LD_A：250 次 Float32 全切換 Int8，body 減少 **68.09%**（741,365→236,561 B）；250 次 accepted、GT first 2/21、any 8/21 不變，但 matched requests 313→312，不可宣稱所有 matching 相同。
- 2 Mbps 無額外 delay：Peer HTTP RTT mean 減少 51.41%；有 20 ms delay：減少 14.19%。
- 30 Mbps 仍使用 Float32。

![5.3c](figures/03_bandwidth.png)

## 4. CPU 資源與運算卸載（5.3d）

固定 30 Mbps c007 egress（0 ms 額外 delay、0% loss）、D2/T2、Source reuse ON、Resource cache OFF。C1/C05/C025 分別為 c007 1/0.5/0.25 core；receiver 1 core、每 Edge 512 MiB。U/A 同 5.3c。各 2 次。

| Case | JPEG | Source Re-ID | CPU seconds | Throttled periods % | Wall s | Body bytes |
|---|---:|---:|---:|---:|---:|---:|
| C1_U | 0.0 | 130.0 | 11.19 | 1.91 | 82.96 | 741,365 |
| C1_A | 0.0 | 130.0 | 11.00 | 1.79 | 82.50 | 741,365 |
| C05_U | 0.0 | 130.0 | 11.51 | 17.19 | 86.14 | 741,365 |
| C05_A | 0.0 | 130.0 | 11.24 | 16.21 | 84.07 | 741,365 |
| C025_U | 0.0 | 130.0 | 20.55 | 60.81 | 132.60 | 741,365 |
| C025_A | 5.5 | 127.5 | 18.01 | 56.84 | 125.80 | 802,061 |

- C025_A 兩次分別觸發 8、3 次 JPEG，共 11/500 Handoff（2.2%）；全部原因為 source_overloaded_offload，且 receiver JPEG Re-ID 計數相符。C025_U 皆 Float32。不是強制模式。
- C025_U→C025_A：c007 累積 CPU 使用時間減少 **12.44%**；wall time 減少 **5.09%**；Host RPC P95 減少 18.31%。兩配對 wall time 各下降 9.58%、0.60%，有波動。
- 代價：HTTP body 增加 **8.19%**；Source Re-ID 130→127.5，JPEG Receiver Re-ID 0→5.5，含 JPEG 的總 Re-ID 1047→1050。目的是降低來源端運算負荷，不是減少全系統推論次數。
- GT first/any 維持 2/21、8/21；250 accepted。

![5.3d](figures/04_cpu_offload.png)

## 5. 報告結論與限制

三項技術貢獻：時空攝影機選擇與預測式共享減少不必要的 Handoff；群組內特徵重用、資源資訊快取及 CPU 推論配置降低處理成本；自適應共享在低頻寬時量化特徵，在來源端 CPU 壓力較高且接收端符合條件時，以 JPEG 將共享特徵提取轉移至接收端。JPEG 增加傳輸量，是網路及運算資源的取捨。

- Defer 有策略及 smoke tests 驗證，但四個實際消融未觸發，不能稱為實際追蹤結果。
- GT first/any 為固定 opportunities 的驗證下界，不是完整 MTMC accuracy/IDF1；accepted 只代表傳輸受理。
- 各階段 baseline、cache、netem、CPU 配額設定不同，改善率不可直接相加或相乘。
- Wall time 為 after-preflight adapter wall time；Peer HTTP RTT 不是純傳播延遲；body bytes 不包含完整 wire bytes/monitoring。
- CPU 使用時間含 tracking subprocess 周邊容器活動，與 adapter timing scope 不同；throttled periods 是被限流週期比例，不是 CPU 使用率。
- 百分比為逐 block 相對變化平均；可能與平均值相除不同。圖中範圍為觀察到的 min–max，不是信賴區間；無獨立 holdout 或統計顯著性結論。

## 6. 證據來源

case_metrics.csv：各 Case n/mean/SD/min/max/median；paired_metrics.csv：每 block 原值、差值與相對變化；pair_summary.csv：配對聚合；run_metrics.csv：56 筆 run；provenance.json：Summary/Matrix hash、source fingerprint 與實體檔案檢查狀態。保留所有原始 Run、GT 檔、矩陣及程式，本彙整不能取代原始資料。

## 7. 指標定義與正式重現

| 指標 | 計算／範圍 |
|---|---|
| Handoff attempts | 每個實際 target dispatch API 嘗試一次；單一 gate 可包含兩個 target |
| Transmissions / Accepted | 實際產生傳輸與接收端受理分開計算，不證明身份正確 |
| Source Re-ID / reuse hits | 群組中實際來源向量提取 / 具有效 donor 的重用。全 Float32/Int8、全部 accepted 的情況下兩者可加總驗證 attempts；不將這關係套用 JPEG/Defer |
| Target local Re-ID | 接收攝影機自身 Local ID 特徵提取；不含 JPEG 共享影像額外 Re-ID |
| HTTP body bytes | 原始 log 的跨 Edge HTTP request JSON body bytes；不含 header、Host relay、監控、TCP/封包 overhead |
| Match rate | matched requests / match attempts，重覆請求及未知 GT 都可能存在；不是 accuracy |
| GT opportunities | 每組唯一 (target camera, GT vehicle ID)，同一區間有同一 ID 的 source observation 且至少一個 target observation 不早於 source；不排除漏檢，不加 TTL 限制 |
| GT first / any | 在上述 21 個機會內，用原始影格 GT、IoU 0.5 關聯及來源事件因果關係驗證首次身份指派 / 任一次 request 的正確恢復 |
| Adapter wall time | after-preflight 之 Host adapter wall time，排除啟動 warmup/reset；不同 timing scope 不直接相除 |
| CPU seconds / throttled periods | c007 容器在指定量測區間的累積 CPU 使用時間 / 被限流週期比例，並非兩個同義的 CPU 使用率 |

四個階段的詳細重現、reference 鏈及分析命令請依原有操作文件：
- [5.3a Repeated ablation](../repeated_ablation.md)
- [5.3b Runtime ablation](../runtime_ablation.md)
- [5.3c Network ablation](../network_ablation.md)
- [5.3d CPU ablation](../cpu_ablation.md)
- [5.4 Final consolidation](../final_experiment_consolidation.md)

各 runner 已綁定本研究原始 reference、原始資料及來源 fingerprint；不應為了新機器「通過」而放寬 comparability、重寫舊 hash 或刪除失敗紀錄。新機器或新資料屬於新實驗，先另行定義與凍結輸入再驗證。若只需讀取及彙整現有實驗，備齊既有 results 後照 5.4 文件執行，不需啟動追蹤或 Docker。參見 [evidence.json](evidence.json) 的原始 SHA-256 與相對路徑。
