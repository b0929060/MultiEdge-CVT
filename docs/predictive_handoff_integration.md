# MultiEdge-CVT — Predictive Handoff 開發成果與整合交接

**交接日期：2026-12-16｜分支：`feature/predictive-handoff`｜Stage 5.1.4a–e**

## 1. 交接摘要

When to Share 模組已完成軌跡估計、Shadow、Active v1、固定 GT 與恢復延遲評估、Cache-aware v2，以及 N0/N1/N2 第一輪真實影片測試。建議整合 v2 作為最終候選，保留 Fixed 預設與 v1 對照；不需再開發 v3。N0 下 v2 獨立減少 21.07% HTTP body bytes、21.08% Source Re-ID calls；搭配 Active Camera Selection 分別減少 25.29%、25.30%。三種網路環境均保留 v1 的 8/21 verified any recovery，固定排程 7/21；共同恢復身份延遲無差異。N2 的完整策略 wall time 初步減少 15.49%，不是同版本多次量測結論。詳細結果、Run ID、RTT/P95 在 [實驗紀錄](predictive_handoff_results.md) 與 [CSV](predictive_handoff_runs.csv)。

## 2. 方法與分工界線

- MotionEstimator：以每個 Source Local ID 的近期 bbox 正規化底部中心、官方影片時間估計中位速度，得到方向、3×3 zone、有限時間的影像邊界 proxy。並非跨攝影機 ETA。
- v1：根據可靠向外運動、歷史 zone/direction timing support 判斷是否提前分享；使用 per-target ACK freshness、保守 fallback。歷史 signed gap 是目標首次與來源末次觀測差，不是旅行時間。
- v2：保留 v1 提前分享，額外允許低速且位置距邊界至少 5%，或可靠非向外運動且 horizon 內無邊界 proxy，在所有目前候選 target 具有近期 ACK、模型/時間/幾何相容且不緊迫時延後到期刷新。低速與非向外狀態不代表必然安全。
- Fixed 間隔 10 frames（本場景 1 s）；predictive min interval 0.5 s、max suppression interval 2 s、freshness min(2 s, TTL)、lead proxy 0.5 s；TTL 15 s。Motion history 5、min observations 3、max gap 2 frames、horizon 1 s、expiration 10 s、min speed 0.015 normalized units/s、min alignment 0.7、max tracks 4096。上限是抑制策略界線，不保證無有效 crop 或失敗時也能完成傳送。
- Camera Selection (Where)、Adaptive Sharing (What)、Dynamic Re-ID Placement (Where to Execute) 仍由原模組決定；未改 Dashboard、Docker 與 Target Re-ID 排程。v2 不直接查遠端 cache、不感知即時網路 RTT、不新增 Re-ID 或額外 RPC。

## 3. 整合時必須保留的介面

| 檔案 | 功能／整合注意事項 |
|---|---|
| `src/predictive_handoff.py` | MotionEstimator、PredictiveShadow（含 active/v2 行為）、policy metadata/hash、per-target state、feedback |
| `src/tracking_integration.py` | `observe_predictive(local_id,frame_id,event_time,bbox,width,height,crop_valid)` 先產生 gate；`source(...)` 仍由 selector 決定 targets，逐 target 傳輸後呼叫 feedback；`due(...)` 原固定 gate |
| `scripts/track_multicam_online.py` | Source 每個 observation（包括 Broadcast）在 gate 前觀測；每個 source frame expire；predictive 才採用新 gate；固定/Shadow 保持舊 gate。Crop validity 必須與真實 slicing/minimum 40×30 一致 |
| `scripts/analyze_predictive_handoff.py` | Shadow signature、虛擬排程與 GT 風險分析 |
| `scripts/analyze_predictive_active.py` | 實際 gate/dispatch/ACK/cost/GT 比較；v1/v2 policy hash 驗證 |
| `scripts/analyze_predictive_recovery.py` | 固定集合恢復延遲、配對差、GT 147/169/183 case events |
| `scripts/smoke_test_predictive*.py` | Motion、Shadow、Active、Cache-aware 四支測試 |

**高風險衝突：** 5.2 若改 tracking loop、RPC 或 feature reuse，不能用整份 ours/theirs 直接覆蓋上述共用檔案。先保留兩邊功能，再驗證 `observe_predictive`、`source`、`feedback` 的 frame/time/target 一致性。Active feedback 目前嚴格對應 pending dispatch；若改成非同步、批次或亂序回傳，需明確重新設計 pending/event ID、每 target 最新結果與 actual delivery 時間語義，不能把 enqueue 當 Accepted。維持 Shadow 虛擬狀態與實際 ACK 分離；Defer、Unconfirmed、Failed、未選中的 target 不能建立新鮮 ACK。保留 JPEG source Re-ID bypass；若優化成單次特徵共用，Source Re-ID calls 與 Handoff attempts 將不再等價，必須更新計數與分析測試，不可沿用舊數字。保留 JSONL `kind=predictive_handoff`/`handoff`、metadata、官方影片時間、`policy_sha256`（參數 fingerprint，非 commit hash）。

## 4. GitHub 整合流程（團隊協調後）

提交本文件及實驗紀錄至 feature 分支，建立 PR 供 review。先由團隊確認 base：若其他組員仍在 camera-selection 或 5.2 分支工作，不要直接 merge main 或覆蓋其分支。推薦從團隊指定的最新整合基準建立獨立 integration branch，再 merge Predictive 與 Optimization；若已有共同整合分支，直接以它為 PR base。不要 force push/rebase 已共享分支。實際 remote HEAD 由整合者確認。

```powershell
git fetch origin
git status --short
git log -5 --oneline origin/feature/predictive-handoff
git branch -r
git ls-remote --heads origin feature/predictive-handoff
```

組員若只想先 review/執行（尚無本地同名分支且工作目錄乾淨）：

```powershell
git switch --track origin/feature/predictive-handoff
```

若本地已有分支：`git switch feature/predictive-handoff`，再 `git pull --ff-only`。整合者確認 base 後自行建立整合分支並合併；遇衝突保留雙方邏輯及測試，不強制接受單一版本。PR merge 前跑回歸與真實影片，保留 feature 分支直到驗收完成。

## 5. 執行環境與必要產物

Windows PowerShell、Conda edge / Python 3.10、Host GPU YOLO11n + ByteTrack、Docker Desktop 三個 Edge container（ONNX/OpenVINO CPU Re-ID）。目前為單工作站模擬多節點，非三台獨立實體設備。資料與模型由團隊依授權提供，不由 Git checkout 帶入：`models/yolo11n.pt`、`models/vehicle_reid.onnx`、`datasets/CityFlowV2/validation/S02/{c007,c006,c009}/vdo.avi`、對應 `gt/gt.txt`、`datasets/CityFlowV2/cam_timestamp/S02.txt`。

| 產物 | 相對路徑 / SHA-256 |
|---|---|
| 歷史模型 | `results/spatiotemporal/S02_train_000_130_official/camera_model.json` / `d41a81f50002bb118b89a274931978a1625da78309d19326c217a6b762927603` |
| Fixed GT set | `results/camera_selection/S02_145_195_fixed.json` / `fa608c1f71ca4ef7a3e7cae3a77b5924407cd5c1be225957e9075de4f5e0395b` |
| v2 policy fingerprint | `00e19fbcc6d7a756422dc9671a372ea4a09d13b77a1f1a0af10631033b04ff6c`（既有設定） |

```powershell
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
$fixed = 'results/camera_selection/S02_145_195_fixed.json'
Get-FileHash $model,$fixed -Algorithm SHA256
$compose = @('-f','docker-compose.yml','-f','docker-compose.netem.yml','-f','docker-compose.monitor.yml','-f','docker-compose.reid.yml')
docker compose @compose ps
python scripts/network_emulation.py clear
python scripts/network_emulation.py show
```

若服務未啟動，依整合版 README 的 Compose 步驟啟動，確認三節點 healthy。官方 offsets c007=0.061、c006=0、c009=0.660 s，manual offsets 全零；不要沿用早期 -8 s。Dashboard/preview 關閉、實驗循序執行。

## 6. 合併後驗收

```powershell
$tests = @('smoke_test_predictive_handoff.py','smoke_test_predictive_shadow.py','smoke_test_predictive_active.py','smoke_test_predictive_cache.py','smoke_test_tracking_integration.py','smoke_test_spatiotemporal_model.py','smoke_test_handoff_gt.py','smoke_test_camera_selection.py','smoke_test_active_camera_selection.py','smoke_test_dashboard_control.py','smoke_test_camera_selection_dashboard.py')
foreach ($test in $tests) {
    python "scripts/$test"
    if ($LASTEXITCODE -ne 0) { throw "FAILED: $test" }
}
python scripts/track_multicam_online.py --help | Select-String 'handoff-schedule|predictive-policy'
```

預設仍是 Fixed、policy v1；要啟用最終候選須明確指定 v2。以下 N0 四組為整合後驗收用，不是要求重跑已完成的 feature 實驗。

```powershell
$common = @('--adaptive','--start','145','--end','195','--offset7','0','--reid-interval','10','--benchmark','--camera-model',$model)
python scripts/track_multicam_online.py @common --camera-selection broadcast --handoff-schedule fixed
python scripts/track_multicam_online.py @common --camera-selection active --handoff-schedule fixed
python scripts/track_multicam_online.py @common --camera-selection broadcast --handoff-schedule predictive --predictive-policy v2
python scripts/track_multicam_online.py @common --camera-selection active --handoff-schedule predictive --predictive-policy v2
```

新 run 以實際輸出的 `results/adaptive_tracking/<Run ID>` 為準。若整合改變 dispatch 路徑，先重驗 Shadow vs Fixed signature，再跑 Active。所有四組先執行 `evaluate_handoff_gt.py --run-dir <run> --iou 0.5`，C2/A 與 D2/B 用 `analyze_predictive_active.py --run-dir <predictive> --fixed-run <fixed> --fixed-set $fixed`；四組用 `analyze_predictive_recovery.py --a <A> --b <B> --c <C2> --d <D2> --fixed-set $fixed --output <new-dir>`。既有分析目錄不得覆寫，Active 可用 `--output` 指定新目錄。已完成 run ID 見實驗紀錄，不需再跑。固定集合相容性若失敗先診斷，不可放寬 checks。

N1/N2 後續同版本測試可用 `python scripts/network_emulation.py set --edge c007 --delay-ms 50 --rate-mbps 10 --loss-pct 0` 或 `--delay-ms 100 --rate-mbps 1 --loss-pct 0`（先 clear），保留 show/probe；最後 clear。Netem 不等於 CLI adaptive bandwidth hint，現有固定 GT 工具不接受任意改 hint。

## 7. 剩餘責任與結案條件

Predictive 功能已可交接。5.2 效能優化、Dashboard 整合由原負責人處理；5.3 共同完成。最終同版本 A/B/C2/D2 × N0/N1/N2 × 至少 3 次，交錯順序、固定硬體及參數，記錄 commit、模型/集合 hash、網路設定、Mean ± SD。另評估獨立影片區間（身份隔離、固定分母），以及真實 Int8/JPEG/Defer/失敗 ACK 情境。若時間不足，明確標成未完成，不把單次開發結果稱作最終泛化證據。原始實驗 ZIP、必要 JSON 模型/集合及資料由團隊共享；不把 datasets/models/results 或大型 logs 推送 Git。
