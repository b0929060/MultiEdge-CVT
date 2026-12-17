# 系統架構與資料流

[返回 README](../../README.md) · [部署指南](deployment.md) · [實驗結果](experiments.md)

## 1. 研究問題與實作邊界

| 問題 | 實作方法 | 對應面向 |
|---|---|---|
| 分享到哪裡？ | 時空攝影機選擇（Who / Where） | Spatula 啟發 |
| 何時共享？ | 預測式排程與 Cache-aware v2（When） | PreActo 啟發 |
| 共享什麼、誰做 Re-ID？ | 資源知情 Float32 / Int8 / JPEG / Defer（What / Where to compute） | E2EC 與動態資源配置概念 |
| 如何減少重複成本？ | 群組內 embedding reuse、snapshot cache、OpenVINO compile tuning | Runtime optimization |

本專題是自建規則式系統原型，非上述論文的完整重製，也沒有訓練一個新的端到端 Re-ID 模型。

## 2. 實際部署與責任分界

| 元件 | 實際執行位置 | 職責 |
|---|---|---|
| Host tracking | Windows Python / NVIDIA GPU | 三個影片流解碼、各自獨立的 YOLO11n + ByteTrack、影片時間對齊、裁切、排程、結果輸出 |
| Host adapter | 同一 Host Python | 啟動每個 Edge 的 Docker exec relay；分派來源/目標 API，彙整實際回應、ACK、事件、預覽 |
| c007 source | Linux Docker / CPU | 監控資源、決定分享 mode、來源 Re-ID、群組內特徵重用、傳輸至接收端 |
| c006/c009 receivers | 各自 Linux Docker / CPU | 接收共享特徵或 JPEG、必要時遠端 Re-ID、cache、目標端本地 Re-ID、相似度比對及 ID registry |
| Dashboard | Host localhost:8501 | 啟動／停止受控 tracking 子程序，讀取現有節點狀態與結果檔，不參與 Re-ID |

每個容器預設 1 CPU core quota、512 MiB 記憶體。正式 P3 使用 OpenVINO T2（2 inference threads、1 stream、Float32 precision hint），**2 threads 不等於分配 2 個 CPU cores**。Host GPU 為實驗工作站 RTX PRO 4000 Blackwell；不同設備結果不必相同。容器透過 Docker bridge 與服務名稱互連，不假設每個攝影機現場已有 GPU。

```mermaid
flowchart TB
  subgraph HOST["Host workstation"]
    V["3 路 AVI / official timestamps"] --> T["Independent YOLO + ByteTrack instances"]
    T --> C["Local track and crop"]
    C --> P["Source motion / camera selection / schedule"]
    C --> A["Target Re-ID / local feature history / match requests"]
    P --> X["TrackingIntegration / host relay"]
    A --> X
    X --> L["Tracking CSV / adaptive JSONL / summary / preview"]
    D["Dashboard :8501"] -->|"Job control"| T
    L --> D
  end
  subgraph EDGE["Docker bridge edge-net"]
    S["c007 :8000<br/>adaptive runtime + CPU Re-ID"]
    R6["c006 :8000<br/>receiver cache / Re-ID / match"]
    R9["c009 :8000<br/>receiver cache / Re-ID / match"]
    S -->|"Float32 / Int8 / JPEG HTTP"| R6
    S -->|"Float32 / Int8 / JPEG HTTP"| R9
    S <-.->|"Resource and peer probes"| R6
    S <-.->|"Resource and peer probes"| R9
    R6 <-.->|"Peer probes"| R9
  end
  X -->|"docker exec relay → loopback HTTP"| S
  X -->|"docker exec relay → loopback HTTP"| R6
  X -->|"docker exec relay → loopback HTTP"| R9
  D -.->|"GET via published localhost ports"| EDGE
```

Host 映射埠是 8007、8006、8009，容器內埠均為 8000。Host relay 使用 stdin/stdout JSON 連到容器內部 API，而 c007 的實際跨節點共享走 Docker bridge HTTP。拓撲圖的三個方向對是健康探測關係；追蹤共享的主動來源固定為 c007，並非任意三節點對等 Handoff。沒有 Cloud、Kubernetes、實體 SDN controller 或 OpenFlow；Linux `tc netem` 是本機網路條件模擬。

## 3. 一次來源觀測的處理

1. 依各攝影機原始 FPS 與時間偏移讀取下一影格，GPU 產生 bounding box 與 Local ID。模型維持每相機獨立 tracker。官方時間按 frame index 計算，不以 Host wall time 取代。
2. c007 的因果運動歷史更新；選擇器提出候選目標。Broadcast 全部分享；Shadow 只記錄建議；Active 在足夠證據下縮小候選集合，模型不相容或證據不足時回退。
3. 排程判斷目前 crop 是否有效、是否應共享。Fixed 依 Re-ID interval（10 frames）。Shadow 記錄虛擬決策而不改變實際固定排程；Predictive 執行實際 gate。
4. 每個實際 gate 形成分享群組。Host 向 c007 的 `/handoff/adaptive` 依序提交每個選中的 target，包含同來源 crop、global ID、video event time、bandwidth hint（若已配置）與 TTL。
5. c007 根據模型可用性、資源快照及 peer 探測，選擇格式、執行必要 Re-ID 並傳遞；回傳實際 mode、傳輸結果與計數。只有確認的 ACK 更新預測排程之 per-target freshness。
6. c006/c009 獨立取得自己的 Local ID 與裁切，Host 透過 `/reid/local` 取得 CPU Re-ID 向量，維持特徵歷史，再請同一 receiver 的 `/match` 比對當地可用共享特徵。固定 threshold = 0.4，adaptive TTL = 15 s，Re-ID history = 5。預測 Global ID 以 source local track 為原始識別，非 GT。
7. 原始事件及統計寫入新 run。Dashboard 監看 job-bound 預覽與使用者選定的歷史 run，兩者彼此獨立。

### 時空模型與時間規則

離線歷史先驗來自 S02 同一場景的 GT 0–130 s，預留 15 s 間隔，開發驗證區間 145–195 s。以同一有效時鐘與原始影格索引計算事件。官方 offsets：c007 0.061 s、c006 0 s、c009 0.660 s；手動校正全部為 0。本系統以時間偏移、exit zone、direction、歷史轉移支援等因果資訊做保守選擇；**未縮小接收端實際影片解碼與 YOLO 搜尋範圍**，本次節省的是分享對象及來源工作。

### 預測排程（Cache-aware v2）

- 運動估計以最近 bbox 軌跡及邊界時間 proxy 考量先驗重疊；不是車輛真實到達 ETA。
- 基本配置：最小刷新間隔 0.5 s、週期上限參數 2.0 s、提前 proxy 0.5 s、freshness 2.0 s；不足動作／模型證據時可回到週期排程。
- v2 在低速度、非向外移動且無邊界事件等低風險狀態下，配合所有相關目標的已確認 freshness 抑制部分刷新；條件性抑制不是無限停止分享。
- Freshness 是 ACK-based proxy（短於 TTL），**不是即時查詢遠端 cache，也不是已成功追蹤到車輛的證明**。Shadow 的 freshness 是反事實條件性的。
- 日誌中的 skip_refresh 是 observation decision 次數，不等於節省的 Handoff 數；Actual gate 與 per-target dispatch 才是實際成本。

## 4. 自適應分享策略

| Mode | 跨節點資料 | 來源共享 Re-ID | 接收共享 Re-ID | 適用情境 |
|---|---|---|---|---|
| Float32 | 512 維浮點 embedding + metadata | 需要（可群組重用） | 不需額外共享影像推論 | 正常或資訊不足時的保守選擇 |
| Int8 | 量化 embedding + codec metadata | 需要（可群組重用） | 反量化，不需影像推論 | 已配置低頻寬 |
| JPEG | 來源 vehicle crop + metadata | 不需 | 需要額外 JPEG Re-ID | 來源忙碌、接收端資源及模型可用且網路條件許可 |
| Defer | 不發起實際傳輸 | 無 | 無 | 無安全可用方式、peer 不健康等 |

注意：Float32/Int8 的 Host → c007 RPC 仍包含 crop；表格是 **Edge-to-Edge** 傳輸，而非整條 Host 路徑。接收端自己的本地追蹤 Re-ID 是另一項成本。Defer 不是成功送達，也沒有在正式四階段消融中實際觸發；已做策略測試。Ambiguous delivery 不盲目重送。

策略預設低頻寬切入 5 Mbps、退出 7 Mbps，JPEG 切入頻寬 20 Mbps、退出 15 Mbps；來源 CPU 高負荷與接收端 CPU、記憶體、queue、RTT、模型 readiness 等共同限制 JPEG。詳細門檻以 repo 的 `configs/sharing_policy.json` 和 `src/sharing_policy.py` 為準。CPU 判斷以 process budget 正規化（非全機使用率）；配置頻寬不是即時可用頻寬估計。未收到可靠健康探測可 Defer；其餘未知資源條件下採保守 Float32 或無安全表示時 Defer。

## 5. Runtime 最佳化與區別

- Source embedding reuse：僅限同一次分享群組、同一來源 crop 的跨目標重用；驗證 donor、group 與實際 Re-ID 計數，不跨時間任意沿用特徵。
- Resource snapshot cache：暫存來源資源快照的群組內短時間重用；receiver fetch 仍分開，命中可能因實際時間與 TTL 波動。
- Target local feature cache：單鏡頭 Local ID 的固定 Re-ID interval 與特徵歷史；與上述兩種 cache 含義不同。
- OpenVINO T2：CPU compile profile，並非改變 Re-ID 架構或容器 CPU 配額。
- RPC Keep-alive：可選實驗機制，本次 P3 正式配置 OFF；Target Refresh Shadow 為離線評估，未啟用成正式主動削減 target workload。

## 6. 模組索引

| 項目 | 核心位置 |
|---|---|
| 時空模型 | `scripts/build_spatiotemporal_model.py`、`src/spatiotemporal_model.py` |
| 攝影機選擇 | `src/camera_selection.py`、`src/active_camera_selection.py` |
| predictive/cache-aware 排程 | `src/predictive_handoff.py` |
| Host 跟蹤與 RPC | `scripts/track_multicam_online.py`、`src/tracking_integration.py`、`scripts/tracking_rpc.py` |
| Edge 策略與服務 | `scripts/edge_server.py`、`src/adaptive_api.py`、`src/adaptive_runtime.py`、`src/sharing_policy.py` |
| 傳輸與 codec | `src/multi_mode_sharing.py`、`src/embedding_codec.py` |
| Re-ID / runtime | `src/reid.py`、`src/reid_workload.py`、`src/source_embedding_reuse.py`、`src/resource_snapshot_cache.py`、`src/openvino_tuning.py` |
| 資源與網路 | `src/resource_monitor.py`、`src/resource_api.py`、`scripts/network_emulation.py` |
| 真實結果評估 | `src/handoff_evaluation.py`、`src/fixed_gt_opportunities.py`、四階段 ablation scripts |
| Dashboard | `scripts/run_dashboard.py`、`scripts/dashboard_control.py`、`dashboard/` |

## 7. 未來方向

完整實體 Edge detector/tracker 部署、雙向多來源 Handoff、多場景獨立評估、完整 MTMC metrics、真正可用頻寬估測、SDN 動態路由與 QoS 控制均可延伸，但不是本版本已實現的結果。
