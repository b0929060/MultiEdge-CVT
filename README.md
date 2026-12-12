# MultiEdge-CVT

**Efficient Cross-Camera Vehicle Tracking through Multi-Edge Collaboration**

基於多邊緣節點協同的高效率跨攝影機車輛追蹤系統。

## 專案簡介

本專案以一至兩部電腦模擬多個 Edge Node，建立跨攝影機車輛身份追蹤架構，並研究在不同運算負載與網路條件下，如何自動選擇資訊交換形式、頻率與時機，在維持追蹤品質的同時降低傳輸量與交接延遲。

研究重點為邊緣節點協同與資源感知策略，而非重新訓練物件偵測或 Re-ID 模型。

- **Spatial-Temporal Analysis / Camera Selection**：利用攝影機拓樸、移動方向與時間窗口篩選候選節點。
- **Predictive Handoff**：預先傳送車輛身份資訊，降低接收端等待時間。
- **Adaptive Information Sharing**：依據來源與接收端運算負載、網路頻寬及交接需求，動態選擇資訊表示形式與更新頻率。

## 系統架構

```mermaid
flowchart TD
    A["Camera c007"] --> B["YOLO11n + ByteTrack"]
    B --> C["Vehicle Re-ID / Feature Cache"]
    C --> D["Handoff Controller"]
    R["Resource Monitor（規劃）"] -.-> D
    P["Camera Selection / Predictive Handoff（規劃）"] -.-> D
    D --> E["HTTP Handoff / Float32"]
    D -.-> F["Adaptive Sharing: Int8 / JPEG（待整合）"]
    E --> G["Edge c006 / c009"]
    F -.-> G
    G --> H["Temporal Filtering + Cosine Matching"]
    H --> I["Global ID Registry"]
```

目前已完成特徵事件重播、Float32 HTTP 傳輸、時間窗口匹配與基礎身份管理。Int8 與 JPEG 已完成離線成本及辨識能力比較，尚未整合至實際跨節點傳輸。資源監控、預測交接及自適應決策仍在規劃階段。

## 開發環境

| 項目 | 設定 |
|---|---|
| OS | Windows / PowerShell |
| Python | 3.10（Conda environment: `edge`） |
| GPU | NVIDIA RTX 4060 Ti 16GB |
| PyTorch | 2.7.1+cu128 |
| Detection | YOLO11n，imgsz=640，conf=0.25，classes=[2,3,5,7] |
| Tracking | ByteTrack，各攝影機維護獨立追蹤狀態 |
| Re-ID | OpenVINO CPU，vehicle-reid-0001 ONNX，512D |
| Communication | FastAPI / Uvicorn / HTTP |
| Dataset | CityFlowV2，validation/S02 |
| Input | 10 FPS per camera |

## 資料集與模型

使用 CityFlowV2 的 S02 場景，選擇 c007 作為來源節點，c006、c009 作為候選接收節點。該場景為道路監控路口，具有重疊視野，並非實際停車場部署。

```mermaid
flowchart LR
    A["c007"] --> B["c006"]
    A --> C["c009"]
```

此圖表示目前的候選通訊拓樸，不代表已驗證的道路行駛方向。

| Camera | Official offset (s) | Effective offset (s) |
|---|---:|---:|
| c007 | 0.061 | 8.061 |
| c006 | 0.000 | 0.000 |
| c009 | 0.660 | 0.660 |

開發片段採校正後共同時間 145–195 秒；c007 使用人工觀察取得的額外校正 `--offset7 -8`，尚未完成全片定量同步驗證。

資料集與模型權重需依原始授權自行取得，放置於下列相對位置：

```text
datasets/CityFlowV2/validation/S02/
models/yolo11n.pt
models/vehicle_reid.onnx
```

- [AI City Challenge](https://www.aicitychallenge.org/)
- [Ultralytics YOLO](https://github.com/ultralytics/ultralytics)
- [OpenVINO vehicle-reid-0001](https://github.com/openvinotoolkit/open_model_zoo/tree/master/models/public/vehicle-reid-0001)

## 使用方式

以下指令均從 repository 根目錄執行。需先建立 Python 3.10 環境，安裝與硬體相容的 PyTorch、Ultralytics、OpenVINO、OpenCV、NumPy、Pandas、SciPy、scikit-learn、lap、FastAPI、Uvicorn、Requests 等套件。

```powershell
conda create -n edge python=3.10 -y
conda activate edge
python -m pip check
python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

### 1. 多攝影機追蹤與特徵事件

```powershell
python scripts/track_multicam.py --start 145 --end 195 --offset7 -8 --display-fps 5
python scripts/track_multicam_reid.py --start 145 --end 195 --offset7 -8 --reid-interval 10 --benchmark
python scripts/track_multicam_online.py --start 145 --end 195 --offset7 -8 --reid-interval 10 --benchmark
```

特徵事件與追蹤結果保存於 `results/multicam_tracking/<run-id>/`。

### 2. 啟動三個節點服務

分別在三個終端機執行：

```powershell
python scripts/edge_server.py --camera c007 --port 8007
python scripts/edge_server.py --camera c006 --port 8006
python scripts/edge_server.py --camera c009 --port 8009
```

| API | 功能 |
|---|---|
| GET `/health` | 節點健康檢查 |
| POST `/handoff` | 接收特徵與身份資訊 |
| GET `/inbox` | 查看交接訊息 |
| POST `/match` | 時間篩選與身份匹配 |
| GET `/identities` | 查看 Local ID → Global ID |
| POST `/reset` | 清除測試狀態（僅供開發環境） |

### 3. 自動交接與資訊共享頻率比較

以包含 `feature_events.npz` 的實驗目錄為輸入，三個服務須保持執行。將 `<run-id>` 替換為實際輸出資料夾名稱。

```powershell
$run = "results/multicam_tracking/<run-id>"
foreach ($interval in @(1, 5, 10)) {
    python scripts/replay_distributed_handoff.py --run-dir "$run" --ttl 15 --send-interval $interval
}
```

每組重播會重置節點狀態。此流程目前由中央重播程序依影片時間觸發 HTTP 請求，並非獨立節點即時推論。

### 4. 資訊表示形式比較

```powershell
python scripts/prepare_reid_crops.py
python scripts/benchmark_information_modes.py --limit 50
python scripts/benchmark_information_modes.py
python scripts/evaluate_information_modes.py
```

Smoke Test 僅供確認流程；正式評估使用完整 1737 張裁切影像。輸出位於 `results/information_modes/`。

## 初步實驗結果

### 多攝影機追蹤與 Re-ID

三路追蹤在校正後、GUI 5 FPS 設定下達到 Aggregate FPS 29.94、平均處理 lag 50.18 ms。無 GUI、640 解析度的兩次 benchmark 平均 51.15 FPS。

整合 Re-ID 後，每 10 frames 更新一次特徵的代表性 benchmark 共處理 1502 frames，Aggregate FPS 為 29.47。不同攝影機的 Re-ID 擷取工作量分別為 c007：176、c006：319、c009：524 次。

### 跨節點通訊與資訊共享頻率

使用 1019 筆時間序列特徵事件、48 個來源 Local ID、129 個目標 Local ID。固定 Float32 傳輸、TTL 15 秒、Cosine threshold 0.4。

| Send interval | Handoff messages | Accepted matches | Payload (KB) | Mean matching (ms) |
|---|---:|---:|---:|---:|
| 1 s | 352 | 53 | 1031.23 | 0.1769 |
| 5 s | 134 | 37 | 392.61 | 0.0909 |
| 10 s | 110 | 36 | 322.32 | 0.1184 |

相較每秒傳送，5 秒與 10 秒策略分別減少約 61.93% 與 68.74% 的 Handoff Payload。Accepted matches 尚未經同輪 GT mapping 評估，不等於正確交接數。Payload 僅計算 Handoff HTTP request body；匹配請求與協定開銷不包含在內。

### 資訊表示形式比較

基於 1737 張 GT vehicle crops，比較 Float32、Int8 與 JPEG 品質 50/75/95，共 8685 筆表示形式測試紀錄。

| Mode | Mean JSON payload (B) | Source Re-ID (ms) | Target Re-ID (ms) | Overall Rank-1 |
|---|---:|---:|---:|---:|
| Float32 | 2760 | 6.112 | 0 | 87.97% |
| Int8 | 739 | 6.112 | 0 | 87.97% |
| JPEG 50 | 15515 | 0 | 6.023 | 88.61% |
| JPEG 75 | 22042 | 0 | 6.013 | 88.61% |
| JPEG 95 | 48349 | 0 | 6.005 | 87.97% |

| Mode | c007→c006 Rank-1 | c007→c009 Rank-1 |
|---|---:|---:|
| Float32 | 78.95% | 96.34% |
| Int8 | 78.95% | 96.34% |
| JPEG 50 | 78.95% | 97.56% |
| JPEG 75 | 78.95% | 97.56% |
| JPEG 95 | 78.95% | 96.34% |

Int8 在本批離線測試保留 Float32 的 Rank-1，平均 JSON Payload 減少約 73.23%。JPEG 50 提供運算卸載的候選方式，但傳輸量約為 Float32 的 5.62 倍。JPEG 模式的來源與目標推論時間為表示形式的成本分配，非獨立容器實測結果。

Rank-1 依兩條路徑的有效 query 加權（共 158 筆）；GT crops 與完整特徵聚合的結果不等於即時交接準確率。JPEG 多辨識一筆 query，不足以證明其辨識能力優於 Float32。

## 自適應資訊交換設計

規劃保留以下三種主要傳輸模式：

| Mode | 適用情境 |
|---|---|
| Float32 Embedding | 固定基準策略 |
| Int8 Embedding | 頻寬有限、來源已有可用特徵 |
| JPEG 50 Crop | 來源運算過載、接收端仍有餘裕且頻寬充足 |

若接收端已持有有效外觀特徵，可考慮 Metadata Only；兩端皆受限時，優先重要交接並降低更新頻率。實際切換條件須經負載、網路與端到端延遲實驗驗證。

## 正式實驗規劃

| 實驗 | 比較策略 | 主要指標 |
|---|---|---|
| 交接基準 | 固定 1/5/10 秒 Float32 | Tracklet-level Precision / Recall |
| 資訊形式 | 固定 Float32 / Int8 / JPEG | Payload、推論成本、Rank-1 |
| 預測交接 | Reactive / Periodic / Predictive | Handoff latency、正確交接率 |
| 自適應共享 | 固定 Float32 / Int8 / JPEG / Adaptive | 準確率、傳輸量、延遲 |
| 完整系統 | Baseline 與各模組消融 | 準確率、傳輸量、延遲 |

規劃使用 Docker Linux containers 模擬不同節點，以 CPU quota、背景負載、工作佇列與 `tc/netem` 控制資源及網路條件。須確認實際傳輸經過受限節點介面，並以吞吐量與 RTT 測試驗證限制有效。固定 Int8 將作為重要對照組，以檢驗自適應決策是否具有額外效益。

## 專案結構

以下列出主要程式入口；資料集、模型及完整生成結果不納入版本控制。

```text
MultiEdge-CVT/
├── src/
│   ├── reid.py
│   ├── feature_cache.py
│   ├── handoff_client.py
│   └── embedding_codec.py
├── scripts/
│   ├── preview_multicam.py
│   ├── track_multicam.py
│   ├── track_multicam_reid.py
│   ├── track_multicam_online.py
│   ├── prepare_reid_crops.py
│   ├── test_real_handoff.py
│   ├── edge_server.py
│   ├── replay_distributed_handoff.py
│   ├── evaluate_tracklet_mapping.py
│   ├── benchmark_information_modes.py
│   └── evaluate_information_modes.py
├── datasets/                 # Local dataset
├── models/                   # Local weights
├── results/                  # Generated outputs
├── .gitignore
└── README.md
```

## Roadmap

- [x] 多攝影機影片同步與 YOLO + ByteTrack
- [x] Vehicle Re-ID、Feature Cache 與特徵事件記錄
- [x] HTTP Handoff 與真實車輛特徵驗證
- [x] 基礎 Global ID Registry
- [x] 自動交接重播與固定共享頻率比較
- [x] Float32 / Int8 / JPEG 離線成本與辨識比較
- [ ] R10-E：同輪 GT mapping 與自動交接準確率基準
- [ ] Int8 / JPEG 跨節點通訊與 Re-ID 卸載整合
- [ ] Docker 多節點部署與資源限制驗證
- [ ] 網路及運算負載監控
- [ ] Camera Selection / Predictive Handoff
- [ ] Adaptive Information Sharing
- [ ] 端到端實驗、消融比較與 Demo

## 目前限制

- CityFlowV2 僅部分車輛具有跨攝影機 GT；未標註車輛不能直接視為錯誤匹配。
- 目前多路影片追蹤為單機循序處理，HTTP 交接使用本機服務與加速事件重播，尚未驗證獨立裝置即時效能。
- Global ID Registry 目前採首次接受後固定身份，尚未完整處理身份衝突、Local ID 重用及錯誤修正。
- 影片時間差、處理 lag、HTTP RTT 與端到端交接延遲必須分開衡量。
- 離線 Rank-1、AUROC 與 Tracklet 層級交接指標不等同於標準 MTMC IDF1。
- 自適應與預測策略的效益尚待正式實驗驗證。
