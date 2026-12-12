# 智慧停車場跨邊緣節點車輛追蹤系統

> 專案進度快照：2026-12-07 23:45（台灣時間）  
> 本機專案：`C:\Users\biolab\edge`  
> **目前停在離線 Vehicle Re-ID 驗證完成。上一輪提出的 `feature_cache.py`、`track_multicam_reid.py` 與 R3 整合實驗均尚未執行。**

## 1. 專案目標與範圍

以一至兩部電腦模擬智慧停車場的多個 Edge Node，在三週內完成可展示的跨攝影機車輛身份追蹤 Demo。重點不是重新訓練偵測模型，而是分散式協同策略：

1. Spatial-Temporal Analysis：利用攝影機拓樸、移動方向及時間窗口縮小候選搜尋範圍。
2. Predictive Handoff：提前傳送車輛身份資訊，使接收節點能更早準備匹配。
3. Adaptive Information Sharing：根據網路與節點負載選擇資訊傳輸方式及特徵更新頻率。

主要比較指標：Global ID 一致性、交接成功率、候選召回率、匹配次數、傳輸量、交接延遲及處理吞吐量。

## 2. 環境與固定設定

| 項目 | 設定 |
|---|---|
| OS | Windows / PowerShell |
| Conda | `edge`（Python 3.10） |
| GPU | NVIDIA RTX 4060 Ti 16GB |
| Driver | 610.88（nvidia-smi 顯示 CUDA 13.3） |
| PyTorch | 2.7.1+cu128，CUDA build 12.8，CUDA available=True |
| Torchvision | 安裝時指定 0.22.1 |
| Detection | YOLO11n，imgsz=640，conf=0.25，classes=[2,3,5,7] |
| Tracking | ByteTrack，各 Camera 獨立狀態；lap 0.5.14 已安裝 |
| Re-ID | OpenVINO CPU，vehicle-reid-0001 原始 ONNX，512D |
| 每路輸入 | 10 FPS |
| GUI | 5 FPS（可調至 2 FPS） |
| Dataset | CityFlowV2 / AICity22_Track1_MTMC_Tracking.zip |
| 主要場景 | validation/S02 |
| 開發片段 | 校正後共同時間 145–195 秒 |

```powershell
conda activate edge
cd C:\Users\biolab\edge
python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
python -m pip check
```

PyTorch 原先為 CPU 版，已改裝 GPU 版；一般推論不需要額外 CUDA Toolkit。Docker 尚未部署。建議保存目前實際套件版本（尚未確認是否已保存）：`python -m pip freeze > requirements-local.txt`。

## 3. 資料集與拓樸

CityFlowV2 提供多攝影機影片、GT 身份與框、ROI、校正資訊、攝影機位置圖及起始時間偏移。原始資料只標註至少經過兩台攝影機的車輛；未標註偵測不能直接當成 false positive。

初期曾測試 S01（c001/c003/c005），後改用 S02（c007/c006/c009），因為希望 c007 能選擇候選節點，而非只展示固定串接順序。

```mermaid
graph TD
  A[c007 / Edge A / Source] --> B[c006 / Edge B]
  A --> C[c009 / Edge C]
```

這是**候選搜尋邏輯拓樸**，不是已證實的道路行駛方向或互斥分支。S02 為同一路口，視野可能重疊；必須允許同一車輛同時在多 Camera 被觀測。c008 暫不使用。

### 時間同步

| Camera | 官方 offset (s) | 手動參數 (s) | Effective offset (s) |
|---|---:|---:|---:|
| c007 | 0.061 | -8.000 | 8.061 |
| c006 | 0.000 | 0.000 | 0.000 |
| c009 | 0.660 | 0.000 | 0.660 |

```text
effective_offset = official_offset - manual_offset
global_time = effective_offset + (frame_id - 1) / fps
local_time = global_time - effective_offset
```

使用者已透過影片觀察確認 c007 約提前 8 秒；目前固定使用 `--offset7 -8`。尚未保存跨整段影片的共同事件定量校正紀錄。官方 ReadMe 也指出影片可能跳幀或停滯，因此不能宣稱完全同步。

**先前未校正的 GT 通行時間及 ID 138/147 的交接順序不可直接沿用。** 下一階段應重新計算校正後的標註時間關係；GT 標註開始/結束不等於真實進出視野，更不等於網路延遲。

## 4. 目前已完成的程式與結果

```text
edge/
├── datasets/CityFlowV2/
│   ├── train/
│   ├── validation/S02/{c006,c007,c008,c009}/
│   ├── cam_timestamp/
│   └── cam_loc/
├── models/
│   ├── yolo11n.pt
│   └── vehicle_reid.onnx
├── scripts/
│   ├── inspect_cityflow.py
│   ├── test_yolo.py
│   ├── preview_multicam.py
│   ├── track_multicam.py
│   ├── prepare_reid_crops.py
│   └── test_reid.py
├── src/
│   └── reid.py
└── results/
    ├── dataset_analysis/
    ├── yolo_test/
    ├── multicam_tracking/
    ├── reid_crops/
    └── reid_evaluation/
```

以上為對話中已建立或成功執行的主要檔案，不是本機目錄的即時掃描結果。

### 4.1 資料分析與單路追蹤（完成）

`inspect_cityflow.py` 輸出 `camera_summary.csv`、`camera_pairs.csv`、`camera_triples.csv`、`vehicle_tracks.csv`。

`test_yolo.py`：S01/c001，300 frames，平均 Tracking 14.82 ms，吞吐量 67.50 FPS；此數值不含完整 GUI/解碼等成本。

`preview_multicam.py`：已完成三路 GT 預覽、時間校正、畫面排列調整；GT 僅用於資料檢查。

### 4.2 三路 YOLO + ByteTrack（完成）

`track_multicam.py` 使用單一 Python 程序依共同時間軸循序處理三路影格，各自維護 Tracker；沒有使用 GT 指派身份。GUI 與 Tracking 更新頻率已分離，不會為了趕上時間而刻意跳過影格。

| 設定 | Frames | Wall time (s) | Aggregate FPS | Mean lag (ms) | P95 lag (ms) | Max lag (ms) |
|---|---:|---:|---:|---:|---:|---:|
| 原始 GUI 640 | 1502 | 65.44 | 22.91 | 6151.80 | 14279.66 | 15433.36 |
| GUI 2 FPS / 640 | 1502 | 50.08 | 29.93 | 40.35 | 64.93 | 84.76 |
| GUI 5 FPS / 640 | 1502 | 50.06 | 29.94 | 50.18 | 79.59 | 108.95 |
| Benchmark 640 #1 | 1502 | 29.96 | 50.03 | — | — | — |
| Benchmark 640 #2 | 1502 | 28.68 | 52.27 | — | — | — |
| Benchmark 480 | 1502 | 26.54 | 56.49 | — | — | — |

以上皆使用 `--offset7 -8`。640 benchmark 平均 51.15 FPS（樣本 SD 1.58，n=2）。480 單次結果較快約 10.4%，但未比較偵測品質，暫時固定 640。GUI 5 FPS 平均 lag 相較原版下降約 99.18%。Lag 是處理相對影片播放時程的落後時間，不是網路或完整顯示延遲。

| Run | 結果資料夾（`results/multicam_tracking/` 下） |
|---|---|
| 原始 GUI | `20261207_225827` |
| 舊 640 benchmark（未校正，不作公平比較） | `20261207_230002` |
| 舊 480 benchmark（未校正） | `20261207_230048` |
| GUI 2 FPS | `20261207_231634` |
| GUI 5 FPS | `20261207_231742` |
| 640 benchmark #1 | `20261207_231850` |
| 640 benchmark #2 | `20261207_232004` |
| 480 benchmark | `20261207_232122` |

```powershell
python .\scripts\track_multicam.py --start 145 --end 195 --offset7 -8 --display-fps 5
python .\scripts\track_multicam.py --start 145 --end 195 --offset7 -8 --imgsz 640 --benchmark
```

輸出 `tracking_results.csv`（Local ID、BBox、center、bottom center 等）、`performance.csv`、可選截圖。原始 GUI CSV 的平均每幀追蹤物件數：c007=2.76、c006=7.17、c009=10.01；這是工作量估計，不是真實唯一車輛數。

### 4.3 離線 Vehicle Re-ID（完成；目前停在此處）

模型：OpenVINO Model Zoo `vehicle-reid-0001`，原始 ONNX，CPU 推論。原模型為 dynamic shape `[?,?,?,?]`，已透過 `model.reshape([1,3,208,208])` 修正；輸出 `[1,512]`。`src/reid.py` 使用 RGB 前處理與 L2 normalization。模型文件：https://github.com/openvinotoolkit/open_model_zoo/tree/master/models/public/vehicle-reid-0001 。

`prepare_reid_crops.py` 使用 GT bbox，最小寬高 40×30，每 Camera/ID 至多五張，偏向大框且在候選中分散取樣；`test_reid.py` 比較單張代表特徵及平均特徵。這是離線能力檢查，不是線上追蹤結果。

| Camera | GT Tracklets | Crops |
|---|---:|---:|
| c007 | 90 | 444 |
| c006 | 124 | 616 |
| c009 | 137 | 677 |
| Total | 351 | 1737 |

| Route | Mode | Same mean | Different mean | AUROC | Rank-1 | ROC threshold |
|---|---|---:|---:|---:|---:|---:|
| 7→6 | Single | .4936 | .0763 | .9952 | 77.63% (59/76) | .2701 |
| 7→6 | Mean | .5487 | .0838 | .9967 | 78.95% (60/76) | .2970 |
| 7→9 | Single | .5681 | .0762 | .9980 | 91.46% (75/82) | .3048 |
| 7→9 | Mean | .6261 | .0868 | .9990 | 96.34% (79/82) | .3243 |

合併有效 query（按路徑計數，非獨立車輛數）：Single 134/158=84.81%，Mean 139/158=87.97%。CPU 特徵擷取 Mean=7.30 ms，P95=9.96 ms；512D float32 原始特徵 2048 Bytes（未含序列化、metadata、協定開銷）。

AUROC 是配對分數的區辨能力，不等於 Top-1 匹配準確率。完整候選庫中 7→6 有 16 筆錯誤 Top-1，7→9 有 3 筆（有 GT 候選的 query）。沒有正確候選的 query 也可能被錯誤接受。

#### Threshold / Margin 探索（已由助手分析 CSV，使用者未需再執行）

Margin = Top-1 similarity − Top-2 similarity。

| Threshold / Margin | 7→6 正確 / 錯誤 | 7→9 正確 / 錯誤 | 合計正確 / 錯誤 |
|---|---:|---:|---:|
| 各路 ROC 門檻 / 0 | 60 / 27 | 79 / 10 | 139 / 37 |
| .40 / 0 | 58 / 19 | 78 / 7 | 136 / 26 |
| .40 / .05 | 53 / 9 | 73 / 5 | 126 / 14 |
| .45 / .05 | 49 / 6 | 72 / 4 | 121 / 10 |
| .50 / .05 | 42 / 6 | 70 / 3 | 112 / 9 |

初始線上參數建議：threshold=.40、margin=.05。此設定在離線資料接受 140 筆，其中正確 126（precision=90%），但也減少正確匹配數。這是同一批開發資料上的探索性結果，並非獨立驗證或最終門檻。

輸出位置：`results/reid_crops/manifest.csv` 與車輛裁切影像；`results/reid_evaluation/` 下 `similarity_single.csv`、`similarity_mean.csv`、`ranking_single.csv`、`ranking_mean.csv`、`tracklet_embeddings.npz`（依腳本設計）。

```powershell
# 已完成，無需重跑，除非修改前處理或模型
python .\scripts\prepare_reid_crops.py
python .\scripts\test_reid.py
```

## 5. 下一步：R3 即時 Tracking + Re-ID 整合（全部未做）

**下次開工從這裡開始，不必重跑前面的 GT 裁切、Tracking benchmark 或離線 Re-ID。**

- [ ] 建立 `src/feature_cache.py`：每台 Camera 各自管理 Local ID、最近有效 embedding、最後擷取 frame、last_seen、bbox；保留最近 5 份並平均後 L2 normalize。
- [ ] 複製現有穩定版本 `track_multicam.py` 為 `scripts/track_multicam_reid.py`，保留原版 Baseline。
- [ ] 新增 `--reid-interval`（10）、`--reid-history`（5），使用現有 CPU `VehicleReID`；新車立即擷取、持續追蹤每 N 幀更新，有效 crop 至少 40×30。
- [ ] 從 YOLO bbox 擷取特徵，禁止讀 GT 指派 Global ID；各 Camera cache 獨立。
- [ ] 記錄 Re-ID 次數、Mean/P95 耗時、每秒擷取率及各 Camera cache 數量；另建議每幀記錄 Re-ID 耗時與擷取次數，方便定位瓶頸。
- [ ] 保存 `features/{c007,c006,c009}.npz`：local_ids、embeddings、last_feature_frames、last_seen_frames、last_bboxes。
- [ ] 執行以下 R3 實驗，確認 1502 frames 完整處理、GUI 約 30 FPS 且無持續 lag；若不足，先調整更新間隔或分離 Worker。

```powershell
Copy-Item .\scripts\track_multicam.py .\scripts\track_multicam_reid.py
# 完成上一輪所述程式修改後才執行：
python .\scripts\track_multicam_reid.py --start 145 --end 195 --offset7 -8 --reid-interval 10 --benchmark
python .\scripts\track_multicam_reid.py --start 145 --end 195 --offset7 -8 --reid-interval 5 --benchmark
python .\scripts\track_multicam_reid.py --start 145 --end 195 --offset7 -8 --reid-interval 10 --display-fps 5
# 若即時性不足，選做：
python .\scripts\track_multicam_reid.py --start 145 --end 195 --offset7 -8 --reid-interval 15 --display-fps 5
```

| ID | Interval | GUI | 狀態 |
|---|---:|---|---|
| B2 | 無 Re-ID | 無 | 完成，640 基準 |
| R3-A | 10 frames | 無 | 未執行 |
| R3-B | 5 frames | 無 | 未執行 |
| R3-C | 10 frames | 5 FPS | 未執行 |
| R3-D | 15 frames | 5 FPS | 選做 |

理論估算：三路每幀全做 Re-ID 約 199.4 crops/s；每 10 幀約 19.94 crops/s、145.6 ms/s 的循序擷取成本。未計入新車、CPU 競爭與排隊。整合後的實測效能未知。

下一次需要回傳：R3-A/B/C 終端輸出、R3-A 的 `tracking_results.csv`、三份 features NPZ（及新增效能記錄）。結束時的 cache snapshot 只能離線分析；正式線上評估必須只使用當時已取得的特徵，建議新增帶時間戳的 feature/event log。

## 6. 後續開發規劃（尚未實作）

| 階段 | 工作 | 驗收條件 |
|---|---|---|
| P1 | R3 整合與效能 | 真實 YOLO crops 特徵與可接受即時性 |
| P2 | Global ID Matching | 同車跨 Camera 繼承 ID；不確定時拒絕或延後；同 Camera 同時不重複指派 |
| P3 | 校正後時空分析 | 重算 GT 時間關係，觀察 c007 實際 bottom-center 軌跡及 Exit/Entry Zone，建立可驗證候選規則 |
| P4 | 多節點部署 | 獨立 Python 程序、FastAPI/HTTP、Docker Compose、獨立本地 cache；Dashboard 不參與身份決策 |
| P5 | Predictive Handoff | 依已觀測軌跡提前送 metadata/embedding，接收端 cache、ACK、去重、TTL、timeout/fallback |
| P6 | Adaptive Sharing | 根據實測 payload、頻寬、queue、處理時間選擇 embedding/crop；調整更新頻率 |
| P7 | 實驗及 Demo | 相同資料與設定比較 Baseline，呈現準確率、通訊成本、延遲及失敗案例 |

Global ID 初期可用 `(camera, local_id)` 映射至全域身份；候選比對使用 cosine similarity、threshold/margin、時間與方向約束，避免重複分配。需支援重疊視野、未知身份及 timeout。不能以 GT ID 或未來完整 tracklet 直接指派線上身份。

Camera Selection：c007 可選 c006、c009 或兩者（不確定時保留候選）；應先證明軌跡能區分目的節點，不硬編碼 ID 138/147。正式實驗的設定應在開發樣本固定後，用保留樣本驗證。

Adaptive Sharing 初版：Metadata 供預告；Embedding 供主要匹配；Crop 用於來源負載高而接收端有餘裕時轉移特徵擷取工作。Full Frame 重新偵測為選做。同一影像同一模型重算不保證更準，也不代表總運算量下降。

## 7. 正式實驗與三週交付計畫

| 實驗 | 比較 | 主要指標 |
|---|---|---|
| E1 時空篩選 | Broadcast / topology / direction + time window | Candidate Recall、比較次數、傳輸量、匹配準確率 |
| E2 交接 | Reactive vs Predictive（固定格式與候選策略） | Handoff latency、成功率、提前準備比例 |
| E3 自適應共享 | Always Embedding / Always Crop / Adaptive（Full Frame 選做） | Payload Bytes、延遲、來源/接收負載、準確率 |
| E4 更新頻率（選做） | 5/10/15 frames vs adaptive | FPS、Re-ID 次數、lag、身份一致性 |

網路模擬可用 Docker Linux `tc/netem`，先驗證 WSL2 支援；建議測試 100/10/1/0.5 Mbps 與 5/30/100/200 ms 額外延遲，最差情境可加 2% loss。皆是待實作控制條件，非實測。節點負載可由 queue/CPU 限制或真實額外任務製造。

第一週：完成 R3、Global ID、校正後拓樸驗證。第二週：獨立程序/通訊、Predictive Handoff、Adaptive Policy。第三週：比較實驗、Dashboard、錄製 Demo；有餘裕再部署第二台電腦。若原課程期限早於三週，以最小可行的跨節點匹配與傳輸策略比較優先。

Demo 建議：三畫面＋Global ID＋候選節點＋Handoff log＋傳輸模式與成本；比較 Broadcast 與選擇性共享，展示至少一個成功及一個不確定/失敗案例。

## 8. 限制與不可宣稱事項

- CityFlowV2 是道路監控場景，不是真實停車場部署；S02 是同一路口，視野可能重疊。
- c007 額外校正由人工觀察確認，仍可能有殘餘/累積誤差；不能把原始 8 秒差異當作 Handoff 的可用提前時間。
- S02 原 validation 已用於開發探索；不能以相同資料宣稱獨立泛化表現。可預先保留車輛/時間片段做測試，並清楚揭露已有探索。
- 目前三路追蹤是單程序循序處理，並非三台獨立 Edge Device；單 GPU 無法證明真實異質設備、功耗或散熱效能。
- GUI lag、影片時間差、跨節點通訊延遲須分開計算。跨設備測時須同步時鐘或使用同端量測。
- 離線 GT Re-ID 使用較佳 crops 與整段特徵，不等同線上結果；AUROC 不等於 IDF1 或交接成功率。
- 時空篩選可能漏掉正確候選；減少搜尋不等於減少 YOLO 推論；轉移運算不等於減少總運算。
- Rule-based Policy 只能驗證所測情境，不能宣稱全域最佳；盲區內無法取得精確車輛位置。
- 暫不自行訓練 YOLO/Re-ID、不做大型停車場部署、不做強化學習或精確世界軌跡預測。

## 9. 進度總表

- [x] GPU/CUDA 環境
- [x] CityFlowV2 資料分析與 S02 拓樸選擇
- [x] 三路影片同步預覽、人工 c007 校正
- [x] 單路與三路 YOLO + ByteTrack
- [x] GUI 更新頻率最佳化與 Benchmark
- [x] GT crops、離線 Re-ID、Single/Mean 比較
- [x] Threshold/Margin 初步 CSV 分析（助手）
- [ ] FeatureCache 與即時 Re-ID 整合（**目前下一步**）
- [ ] R3-A/B/C 效能驗證
- [ ] Global ID Matching
- [ ] 校正後時空關聯、Camera Selection
- [ ] 獨立 Edge Node / Docker / 通訊
- [ ] Predictive Handoff
- [ ] Adaptive Information Sharing
- [ ] 正式實驗、Demo、期末報告

---

紀錄依據：截至 2026-12-07 23:45 的對話、使用者終端輸出、資料集 README/offset 與上傳的 CSV。未完成項目均為規劃，不代表已建立檔案或已取得實驗結果。
