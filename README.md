# MultiEdge-CVT

**基於多邊緣節點協同與自適應資訊共享之車輛追蹤系統**

Multi-Edge Collaborative Vehicle Tracking — 國立臺北科技大學邊緣運算課程專題。

本專題探討多攝影機視野間的車輛身份交接（Handoff）：在網路與邊緣運算資源受限時，如何選擇分享的對象、時機與資料形式，以降低不必要的傳輸及 Re-ID 運算成本。以 CityFlowV2 S02 三攝影機資料驗證系統；屬於智慧停車場應用概念的**道路影片原型**，不是已部署於真實停車場的產品。

## 系統功能

- **多攝影機追蹤**：Host GPU 執行 YOLO11n 車輛偵測和 ByteTrack 單鏡頭追蹤，使用官方影片時間偏移對齊。
- **時空攝影機選擇**：歷史 GT 建立轉移、離開區域及方向的統計先驗，線上依據運動歷史選擇接收節點；證據不足時保守回退。
- **預測式 Handoff**：結合因果運動估計及 per-target ACK freshness，在必要時提前分享、週期刷新或抑制低風險刷新。
- **自適應資訊共享**：Float32、Int8、JPEG、Defer；依 Edge 資源、模型可用性、連線狀態及已設定的頻寬條件決定傳遞方式。
- **推論與通訊最佳化**：跨目標群組內 Source Embedding Reuse、Resource Snapshot Cache、OpenVINO CPU T2；RPC Keep-alive 為可選實驗功能，正式配置關閉。
- **Dashboard**：節點資源、網路拓撲、實驗控制、三鏡頭追蹤監看、攝影機選擇、預測式共享、效能最佳化、事件與身份映射及歷史紀錄。

## 架構概覽

```mermaid
flowchart LR
  V["CityFlowV2 S02<br/>c007 / c006 / c009"] --> H["Host：GPU YOLO + ByteTrack<br/>時空選擇 / 預測排程"]
  H -->|"Host RPC：來源裁切"| S["Edge c007<br/>自適應策略 / CPU Re-ID"]
  H -->|"Host RPC：本地裁切與 match"| R1["Edge c006<br/>CPU Re-ID / cache / match"]
  H -->|"Host RPC：本地裁切與 match"| R2["Edge c009<br/>CPU Re-ID / cache / match"]
  S -->|"Edge-to-Edge HTTP"| R1
  S -->|"Edge-to-Edge HTTP"| R2
  H --> L["結果、事件及預覽檔案"]
  S -.-> D["本機 Dashboard"]
  R1 -.-> D
  R2 -.-> D
  L --> D
  D -.->|"啟動 / 停止子程序"| H
```

三個 Edge 為本機 Docker 容器，而非三台實體 GPU 設備。影片解碼、YOLO 和 ByteTrack 尚未移入容器；容器 CPU 執行 Re-ID、分享、註冊與比對。Host 不作為跨 Edge 特徵的中央比對伺服器；c007 向 c006/c009 進行容器內網路 HTTP 傳輸。Dashboard 為同一台機器的控制及觀測介面。詳見[系統架構](docs/final/architecture.md)。

## 實驗主要結果

以下為四個獨立消融階段的實測結果，各自使用對應控制條件；共 56 次執行同一個開發影片區間（S02 145–195 s）。

| 方法／比較 | 測量結果 |
|---|---|
| Active selection + Predictive v2（A → D2） | Handoff attempts 334 → 250（−25.15%）；HTTP body 990,342 → 741,365 B（−25.14%） |
| Source embedding reuse（P0 → P1） | Source Re-ID 250 → 130（−48.00%） |
| Runtime 組合（P0 → P3） | 平均 adapter wall time 122.45 → 85.54 s；配對相對減幅 30.16% |
| 2 Mbps 頻寬知情策略（L_U → L_A） | 250 次 Float32 全切換 Int8；HTTP body 741,365 → 236,561 B（−68.09%） |
| 0.25 CPU core 來源端卸載（C025_U → C025_A） | 兩次實驗共觸發 11 次 JPEG；來源 CPU seconds 配對減幅 12.44%，HTTP body 增加 8.19% |

這些百分比不能相加或相乘。A 已使用 Runtime 最佳化，非完全未最佳化版本；GT 評估使用固定 21 個交接機會的正確恢復下界，並非完整 MTMC IDF1 或獨立測試集成績。完整設定、結果、圖表與限制見[正式實驗結果](docs/final/experiments.md)。

## 快速開始

1. 使用 Windows PowerShell、Conda `edge` 環境、CUDA 可用的 Host、Docker Desktop Linux containers 與 Compose v2。
2. 準備 CityFlowV2 S02、`models/yolo11n.pt`、`models/vehicle_reid.onnx` 及相容的歷史攝影機模型。資料與權重不隨 Git 提供；依[完整部署指南](docs/final/deployment.md)取得和校驗。
3. 初次部署或映像需要更新時，在 repo 根目錄：

```powershell
$env:MULTIEDGE_OV_PROFILE = "t2"
$env:MULTIEDGE_SOURCE_REUSE = "1"
$env:MULTIEDGE_RESOURCE_CACHE = "1"
$env:MULTIEDGE_RPC_KEEPALIVE = "0"
$env:MULTIEDGE_RPC_DIAGNOSTICS = "0"

$compose = @("-f","docker-compose.yml","-f","docker-compose.netem.yml","-f","docker-compose.monitor.yml","-f","docker-compose.reid.yml")
docker compose @compose up -d --build --wait
docker compose @compose ps
python scripts/network_emulation.py show
```

4. 三個節點正常後，使用同一個已設定環境啟動 Dashboard（未完成 warm-up 請先依部署指南操作）：

```powershell
python scripts/run_dashboard.py
```

瀏覽器開啟 <http://127.0.0.1:8501>。設定 145–195 s、Both targets、Active、Predictive、Cache-aware v2、官方時間模型、Benchmark ON、網頁預覽 ON。以[期末 Demo 指南](docs/final/demo.md)完成展示。

## Repository 導覽

| 目錄／檔案 | 功能 |
|---|---|
| `src/` | 追蹤整合、攝影機選擇、預測排程、Re-ID、共享策略、資源監控與快取 |
| `scripts/track_multicam_online.py` | Host 影片解碼、GPU 偵測追蹤與整合入口 |
| `scripts/edge_server.py` | Edge HTTP 服務 |
| `scripts/run_dashboard.py`、`dashboard/` | 本機 Web Dashboard |
| `docker-compose*.yml`、`Dockerfile` | 邊緣容器部署 |
| `configs/sharing_policy.json` | 自適應共享策略設定 |
| `scripts/run_*ablation.py` | 四階段正式消融實驗 |
| `scripts/smoke_test_*.py` | 模組驗證與回歸測試 |
| `docs/` | 各開發階段、部署、實驗與交接紀錄 |
| `datasets/`、`models/`、`results/` | 本機輸入與生成證據；不要盲目提交大型資料 |

## 驗證及文件

- [系統架構與資料流](docs/final/architecture.md)
- [安裝、部署、資料與模型準備](docs/final/deployment.md)
- [Dashboard 與期末展示](docs/final/demo.md)
- [實驗結果、指標定義及限制](docs/final/experiments.md)
- [最終驗收與重現交接](docs/final/acceptance.md)
- [實驗證據彙整工具](docs/final_experiment_consolidation.md)
- [最終驗收流程（Stage 5.5a）](docs/final_acceptance.md)

Stage 5.5a：31/31 自動回歸測試、4/4 原始實驗矩陣驗證、三節點 Deployment/Live Demo 通過；Dashboard 手動檢查由操作者確認通過。Live Demo 不列入效能基準。專題實驗目前只涵蓋 S02 三攝影機開發區間，尚未證明獨立影片泛化、實體 Edge 即時效能或 SDN controller 部署。

資料集、模型和第三方套件遵循各自授權及使用條件。本文件不替第三方資產新增再散布許可；請以組內有權使用的正式來源為準。
