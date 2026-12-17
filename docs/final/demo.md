# Dashboard 操作與期末展示腳本

[返回 README](../../README.md) · [部署指南](deployment.md) · [正式實驗結果](experiments.md)

建議展示「正常條件下的實際追蹤 + 已完成的資源限制實驗證據」。不需要現場等待 56 次消融，也不要在展示時臨時強制觸發 JPEG 或 Defer。

## 展示前

- 確認場地的 Host GPU、三個 Edge 容器、模型與影片可用。
- P3：T2、Source reuse ON、Resource cache ON、Keep-alive OFF、Diagnostics OFF；所有容器 1 core / 512 MiB。
- 三個 root qdisc 都是 noqueue；暫不套用流量限制。
- 啟動 Dashboard，確認 3/3 ONLINE、3/3 READY。第一次 warmup 按[部署指南](deployment.md)處理。
- 保留已完成的 A / D2 實驗（需要原 run 目錄才能在介面選取）；另備 [四組結果圖表](experiments.md) 及一份已完成追蹤的圖片／影片作備援。不要把靜態備援稱為即時執行。
- 停止其他 tracking/benchmark，避免互相 reset。

## 正常追蹤展示設定

| 控制欄位 | 值 |
|---|---|
| Start / End | 145 / 195 s |
| Re-ID interval | 10 |
| Target | c006 + c009 |
| Camera selection | Active |
| Handoff schedule | Predictive |
| Predictive policy | Cache-aware v2 |
| Camera model | S02_train_000_130_official |
| Offset7 | 0 |
| Benchmark | ON |
| 網頁預覽（額外開銷） | ON |
| 已套用網路條件 | noqueue（Configured bandwidth unknown） |

Benchmark 在此用於避免 OpenCV 顯示負擔；Web preview 另有開銷，這次不是效能計時比較。實驗控制中的 Rate 文字不是已配置 bandwidth，未按套用就不改變 qdisc。

## 依序展示（建議 4–6 分鐘）

| 順序 | 畫面與操作 | 講解重點 |
|---|---|---|
| 1 | 節點資源、網路拓撲 | 三個 Docker Edge，CPU、記憶體、queue、model ready；六個 HTTP probe 方向，不代表實體攝影機位置 |
| 2 | 實驗控制：照表選擇，啟動追蹤 | Host GPU 追蹤，Edge CPU Re-ID；選擇器、排程、共享模式是不同決策層 |
| 3 | 即時追蹤監看 | c007 來源、c006/c009 接收，L 為 Local ID，G 為預測 Global ID；線條只代表已觀測傳輸，非網路中的封包位置 |
| 4 | 追蹤進行時 Uncheck Follow latest，選擇舊 run，再切回最新 | 上方 live monitor 對應 controller job，不隨歷史選擇改變。下方研究資料對應選定 run |
| 5 | 攝影機選擇／預測式共享 | 舊 A 全候選傳遞；D2 用 Active 及 predictive v2 減少發送，單次 gate 可派往一或兩台。展示 actual、candidate、reason、ACK proxy |
| 6 | 效能最佳化 | Source Re-ID 130 + reuse hits 120 = 250 attempts（此全 Float32 run）。比 A 的 167/167 更少 hit 並非效能退化，而是分享組合減少。Target local Re-ID 917 不變 |
| 7 | 歷史及結果圖表 | 250 accepted 只是傳輸受理；GT 下界另算。用正式消融結果說明低頻寬 Int8 及 CPU 壓力 JPEG offload，不宣稱本次 live 必然切換 mode |

正常工作站已驗收 run `20261217_181131` 的參考：1502 frames、250 handoff attempts/accepted、130 source calls、120 embedding reuse hits、917 target calls、741,365 B 邊緣 HTTP body，完成後保留最後可用影格。Resource cache hits 與執行時間可能因時間／負載不同。請以實際跑出來的 run 為準，不以該組固定數字冒充新結果。

## Dashboard 指標怎麼讀

| 區塊 | 解讀方式 |
|---|---|
| 節點資源 | cgroup quota/實際 memory snapshot、queue、sample age；不是整台 Host 的 GPU 使用率 |
| 網路拓撲 | Probe HTTP RTT，非即時頻寬量測、純網路傳播延遲或車流物理方向 |
| Handoff / Accepted | 來源對目標的實際嘗試 / 接收端受理；分開看 scope |
| Match rate | matched requests / match attempts，不是 GT accuracy |
| Camera selection | candidates − actual filtered = actual attempts（該 active run 的相關統計範圍）；不要跨選定 run 混算 |
| Predictive | evaluated、gates、skip refresh 與 actual shared groups 為不同單位 |
| Resource accounting | cache fetch/hit 與 embedding reuse 是不同成本；歷史編譯報告與現在容器配置分開 |
| Decision log / Global ID mapping | 模式原因、結果及預測身份，不能當成人工 GT 標註 |
| History | 不同影片時間、預覽開關、quota、profile、policy 的 wall time 不直接比較 |

## 快速講解研究結果

1. **分享策略**：A 已有 runtime 最佳化但採 Broadcast + Fixed；D2 加入選擇與預測後，334 → 250 handoffs，少約四分之一邊緣 HTTP body。
2. **Runtime**：固定 D2，來源特徵同一分享群組重用，加上資源快照 cache 和 CPU compile profile，P0 → P3 配對 wall time 減少 30.16%。
3. **低頻寬**：2 Mbps 時提供配置資訊，Float32 → Int8，body 減少 68.09%，不是實測總網路吞吐量節省。
4. **低 CPU quota**：0.25 core 在部分機會將來源共享 Re-ID 轉往接收端，實際有 11 個 JPEG handoff；來源 CPU seconds 下降 12.44%，代價是 body 平均增加 8.19%。
5. **保守結論**：固定 21 GT opportunities 的已驗證正確 recovery 未損失（相應比較），但不是完整跨鏡追蹤 accuracy，更無獨立 holdout 宣稱。

## 展示異常時

若畫面無更新，先核對 controller job 狀態、preview checkbox、run binding 與 stdout，不要重複按啟動。若 502、delivery unknown、網路 qdisc 異常，保存 logs，停止現場重跑並改用清楚標示「已完成正式實驗」的歷史畫面／圖表。一般完成時應看到 EXITED_OK / completed final available frames，而不是虛假的即時動畫。結束後確認無正在執行的 tracking job，再關閉 Dashboard（Ctrl+C）及依需要停止容器。
