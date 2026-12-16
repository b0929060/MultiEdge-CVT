# Predictive Handoff 實驗紀錄（Stage 5.1.4）

2026-12-16｜開發區間驗證，非最終獨立測試。對應 `feature/predictive-handoff`。

## 1. 設定與比較定義

CityFlowV2 validation S02，官方影片時間 [145,195) 秒；c007 為來源，c006/c009 為目標，10 FPS，manual offsets 全為 0。歷史模型 [0,130)，guard [130,145)，固定評估集合 21 個 target/GT pairs（c006:7、c009:14）。模型歷史支持 c009 較充分，不能把 signed gap 當 ETA。Re-ID interval 10 frames、TTL 15 s、similarity threshold 0.4、GT IoU 0.5。所有本表實際 handoff 均 Float32 且 Accepted，未設定 adaptive bandwidth hint；N1/N2 為 c007 egress netem，不代表策略知道頻寬。

| 環境 | 頻寬上限 | netem delay | loss |
|---|---:|---:|---:|
| N0 | 無限制 | 0 ms | 0% |
| N1 | 10 Mbps | 50 ms | 0% |
| N2 | 1 Mbps | 100 ms | 0% |

A/B：Fixed + Broadcast/Active camera selection；C1/D1：v1；C2/D2：v2。所有數值為每條件一次量測。N0 的 A/B 採 v2 階段重新量測的基準；v1 原始 N0 A/B 為 20261216_180445 / 20261216_180740（167.07 / 167.99 s），不混為同版本配對。N1/N2 使用早期 Fixed 基準，牆鐘比較屬跨開發版本初步結果。

## 2. 通訊與運算成本

三種網路條件下計數一致；表列 N0（原始數據與 RTT/P95 見同目錄 CSV）。

| 指標 | A | B | C1 | D1 | C2 | D2 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Sharing groups | 166 | 166 | 171 | 167 | 131 | 129 |
| Handoff attempts | 332 | 317 | 342 | 323 | 262 | 248 |
| Accepted | 332 | 317 | 342 | 323 | 262 | 248 |
| Source Re-ID | 332 | 317 | 342 | 323 | 262 | 248 |
| Target Re-ID | 843 | 843 | 843 | 843 | 843 | 843 |
| HTTP body bytes | 984,410 | 939,891 | 1,014,036 | 957,664 | 777,038 | 735,433 |
| Matched requests | 325 | 325 | 325 | 325 | 318 | 318 |
| Unique target assignments | 54 | 54 | 54 | 54 | 53 | 53 |
| Verified first /21 | 2 | 2 | 2 | 2 | 2 | 2 |
| Verified any /21 | 7 | 7 | 8 | 8 | 8 | 8 |

A→C2：分享及來源 Re-ID −21.08%，HTTP body bytes −21.07%；B→D2：來源 Re-ID −21.77%、bytes −21.75%；A→D2：來源 Re-ID −25.30%、bytes −25.29%。HTTP body bytes 不含所有協定開銷，不能稱為完整線路流量。Target Re-ID 843 次不變。v2 的 matched requests 從 325 降至 318、unique assignments 54→53，不可宣稱整體追蹤準確率完全不變。

## 3. Wall time 與配對比較

| 環境 | A | B | C1 | D1 | C2 | D2 | A→C2 減少 | A→D2 減少 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| N0 | 175.40 | 170.69 | 172.38 | 167.22 | 158.65 | 157.32 | 9.55% | 10.31% |
| N1 | 222.55 | 221.75 | 228.42 | 226.86 | 212.75 | 213.01 | 4.41% | 4.29% |
| N2 | 299.12 | 291.86 | 309.30 | 302.49 | 268.93 | 252.79 | 10.09% | 15.49% |

單位秒，adapter wall time after preflight；不是端到端即時性。N2 的 A→D2 15.49% 是初步跨版本量測。Peer HTTP RTT 與 Host RPC RTT 為不同指標，不與影片時間延遲相加；完整數據見 CSV。尚無 Mean ± SD。

## 4. 身份與延遲

三種環境的 fixed GT 結果一致：A/B 7/21、C1/D1/C2/D2 8/21 verified any；皆 2/21 verified first。v2 相對 Fixed 保留七個身份、新增 c009 GT 147 的驗證、沒有已驗證身份遺失。c006 2/7；c009 Fixed 5/14、Predictive 6/14。固定集合的 target GT associated 19、queried 16。Unknown 不等於錯誤；此為 recovery lower bound，非 IDF1 或完整 tracking accuracy。

已恢復身份的平均/中位影片時間延遲：Fixed 1.557/1.600 s；Predictive 1.550/1.550 s。七個共同身份配對差 0 s，不能主張降低恢復延遲。GT 147：Fixed source local 88 frame 1724（Unknown），Predictive v1 source frame 1720（GT 147），兩者 target local 361 frame 1799 都有 match；v1 的原始事件證實 predictive_share、fixed_due=False。改善是事件可驗證性，不是證明救回原本失敗的追蹤。v2 保留 GT 147、138、155、161、167、169、183、190（target/ID pairs）。

## 5. Shadow 與策略演進

v1 Broadcast/Active 虛擬群組 171/167，實際同數，高於 Fixed 166；v2 Shadow 虛擬 153/152，Active 實際 131/129。Shadow 保留 Fixed 實際 dispatch；虛擬 ACK 僅能使用與實際事件重合的條件式證據。Active 真實 ACK 能提供更多 freshness 證據，符合額外抑制的解釋；未對所有事件建立因果歸因。v2 Broadcast/Active 實際提前分享 12/11，平均相對固定刷新提前 0.375/0.364 s，非實際抵達提前量。逐影格 skip 不等於省掉的分享群組。

## 6. Run registry

根目錄 `results/adaptive_tracking/`，以下可直接代入分析命令。CSV 保留每個 run 的完整摘要數值。

| 環境 | A | B | C1 | D1 | C2 | D2 |
|---|---|---|---|---|---|---|
| N0 | `20261216_192201` | `20261216_192515` | `20261216_181044` | `20261216_181351` | `20261216_193725` | `20261216_194024` |
| N1 | `20261216_182856` | `20261216_183248` | `20261216_183720` | `20261216_184136` | `20261216_195236` | `20261216_195627` |
| N2 | `20261216_185139` | `20261216_185649` | `20261216_190157` | `20261216_190801` | `20261216_200032` | `20261216_200519` |

早期 Shadow v1：S1 20261216_173813、S2 20261216_174128、S3 20261216_174435、S4 20261216_174738。Shadow v2：S5 20261216_192827、S6 20261216_193145。N0 v1 原 Fixed 基準見第 1 節。

## 7. 證據來源與剩餘工作

開發實驗封存：`predictive_shadow_results.zip`、`predictive_active_results.zip`、`stage_5.1.4d_results.zip`、`predictive_N2_results.zip`、`predictive_v2_shadow_results.zip`、`predictive_v2_active_results.zip`、`predictive_v2_network_results.zip`、`predictive_v2_final_analysis.zip`。主表及 CSV 由 active analyzer summary 抽取；配對延遲由 final analysis recovery summary 核對。原始 log/影片/model 不放進 Git；由團隊共享保存。待整合後同 commit 同硬體重複三次、交錯順序；另找不與歷史模型/開發區間重疊且身份隔離的測試集合。尚未有真實影片的 Int8/JPEG/Defer/失敗 ACK 測試；同步架構、單機三容器、GT 覆蓋不足限制結論。N1/N2 頻寬和延遲同時改變，不能分離兩者因果效果。
