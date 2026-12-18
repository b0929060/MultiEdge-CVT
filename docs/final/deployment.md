# 安裝、資料準備與部署指南

[返回 README](../../README.md) · [系統架構](architecture.md) · [Demo](demo.md)

以下以已驗收的 Windows 工作站、PowerShell、Conda `edge`、Docker Desktop（Linux containers）為基準。新組員不需要重跑 56 組實驗才能使用系統。

## 1. 確認 Git 版本

首次取得 repository：

```powershell
git clone https://github.com/b0929060/MultiEdge-CVT.git
cd MultiEdge-CVT
git fetch origin
git switch --track origin/integration/predictive-performance
git status
git log -1 --oneline
```

已有 checkout 則先確認工作樹乾淨，`git fetch origin` 後切至現有 `integration/predictive-performance`，用 `git pull --ff-only` 同步。若沒有該本地 branch 才使用上方 track 指令。不要從 main 的早期 README 或單一 feature branch 開發版本開始部署。正式交付會在後續 Git 整合階段指定 commit/tag；截至 Stage 5.5b 尚未宣稱已 merge main。

## 2. Host Python 與 GPU

- NVIDIA GPU 與驅動、CUDA 可用的 PyTorch、Conda、Git、Docker Desktop（WSL2 或可用的 Linux backend）、Compose v2。
- Host 使用 Python、numpy、OpenCV、PyTorch + CUDA、Ultralytics、OpenVINO、pandas、matplotlib 等依賴；Edge 端依賴由現有 Dockerfile 與 requirements 檔安裝，不必在 Windows Host 照搬 Linux 套件。
- 所有正式效能數字來自同一台 GPU 工作站與既有 `edge` 環境。精確 Host 版本清單未隨驗收 JSON 提供，不能用任意最新版本聲稱可完全重現。

**已驗收工作站**：在 repo 根目錄執行以下讀取檢查，不必要重新安裝。

```powershell
conda activate edge
python --version
python -c "import torch,cv2,numpy,ultralytics,openvino,pandas,matplotlib; print('CUDA:',torch.cuda.is_available()); print('Torch:',torch.__version__); print('Torch CUDA:',torch.version.cuda); print('GPU:',torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'N/A'); print('OpenCV:',cv2.__version__); print('OpenVINO:',openvino.__version__)"
if ($LASTEXITCODE -ne 0) { throw "Host dependency check failed" }
python -c "import torch; assert torch.cuda.is_available(), 'CUDA unavailable'"
if ($LASTEXITCODE -ne 0) { throw "GPU check failed" }
docker version
docker compose version
```

**新工作站**：優先向原工作站操作者取得實測環境紀錄，而非把環境名稱當成依賴規格。在原機、已激活的 `edge` 環境執行（保存到 Git 之外，移除本機 prefix、私人路徑、token 或私有來源後分享）：

```powershell
$handoff = Join-Path $HOME "MultiEdge-CVT_handoff"
New-Item -ItemType Directory -Force $handoff | Out-Null
conda env export --no-builds | Set-Content -Encoding utf8 (Join-Path $handoff "edge-environment.yml")
python -m pip freeze | Set-Content -Encoding utf8 (Join-Path $handoff "edge-pip-freeze.txt")
nvidia-smi | Out-File (Join-Path $handoff "nvidia-smi.txt")
```

新機依取得且已檢查的 YAML 重建相容環境（例如不存在同名 env 時，`conda env create -n edge -f edge-environment.yml`），或依原工作站版本清單安裝相容 GPU 版 PyTorch 與其餘 Host 相依套件。若有平台專屬 CUDA wheel 或本機 editable install，先依該平台適配，不能直接用 CPU-only PyTorch 取代。完成後再執行上述 import/CUDA 檢查。若 repository 自帶經團隊確認的 Host 安裝說明，保留其細節。不要在已驗收環境直接執行全面升級。

## 3. 資料與權重

預期路徑（相對 repo 根目錄）：

資料集下載連結（Track 1: City-Scale Multi-Camera Vehicle Tracking）：

```powershell
https://www.aicitychallenge.org/2022-data-and-evaluation/
```

reid權重下載：

```powershell
mkdir -p models

wget https://storage.openvinotoolkit.org/repositories/open_model_zoo/public/2022.1/vehicle-reid-0001/osnet_ain_x1_0_vehicle_reid.onnx -O models/vehicle_reid.onnx
```

```text
datasets/CityFlowV2/
  cam_timestamp/S02.txt
  validation/S02/
    c007/vdo.avi
    c007/gt/gt.txt
    c006/vdo.avi
    c006/gt/gt.txt
    c009/vdo.avi
    c009/gt/gt.txt
models/
  yolo11n.pt
  vehicle_reid.onnx
results/
  spatiotemporal/S02_train_000_130_official/camera_model.json
  camera_selection/S02_145_195_fixed.json   # 評估用，不是 Demo 推論輸入
```

CityFlowV2 請依團隊原始合法取得方式；Re-ID ONNX 為組內凍結的 208×208 RGB 輸入、512 維 embedding 模型，不可拿任意 512 維 ONNX 代替。精確來源、模型使用權及授權條件仍須由原模型／資料持有人交接。檔案不隨這個文件包提供，也不要將完整資料集、模型與私人結果上傳 GitHub。正式取用需使用相同檔案 bytes；以 [evidence.json](evidence.json) 的 `inputs` 驗證 SHA-256。

```powershell
Get-FileHash models/yolo11n.pt, models/vehicle_reid.onnx -Algorithm SHA256
Get-FileHash datasets/CityFlowV2/cam_timestamp/S02.txt -Algorithm SHA256
Get-FileHash results/spatiotemporal/S02_train_000_130_official/camera_model.json -Algorithm SHA256
```

若要逐一檢查全部正式輸入，可在 repo 根目錄使用文件內的 hash 清單：

```powershell
$evidence = Get-Content docs/final/evidence.json -Raw | ConvertFrom-Json
foreach ($entry in $evidence.inputs.PSObject.Properties) {
    $path = $entry.Name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing input: $path" }
    $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $entry.Value.sha256) { throw "Input hash differs: $path" }
    Write-Host "OK $path"
}
```

這會讀取原始 AVI，可能花一點時間。只做功能 Demo 時可以缺少固定 GT set（不做 exact 全套 evidence 檢查）；若正式重現則全部需要。在另一環境重建 camera model 的 JSON bytes 未必相同，不能取代凍結的研究輸入。

### 缺少攝影機模型時的功能重建

優先直接複製原實驗模型。若確實沒有，可使用同一歷史區間及官方時間重建相容模型（輸出資料夾必須不存在）。此操作只適合準備功能 Demo 或新一輪明確標記的實驗：

```powershell
python scripts/build_spatiotemporal_model.py --dataset-root datasets/CityFlowV2 --output results/spatiotemporal/S02_train_000_130_official --train-start 0 --train-end 130 --test-start 145 --test-end 195 --offset6 0 --offset7 0 --offset9 0
if ($LASTEXITCODE -ne 0) { throw "Camera model build failed" }
```

Dashboard 需使用 catalog 內相容模型。若與 evidence SHA 不同，不得用新 hash 改寫舊研究證據。

固定 GT set 用於正式評估，優先從已驗收工作站複製原始 `S02_145_195_fixed.json`。如果要建立新實驗的 set，`scripts/compare_camera_selection.py build --shadow-run <compatible-shadow-run> --output <new-file>` 可從相容、官方時間的 Shadow reference 建立；新 set 不代表已復原舊研究的 bytes 或原始 reference。

## 4. Docker 啟動

**首次部署、已確認映像過舊或已確認需要恢復 base P3** 才需要 build / recreate。已正常運作的期末工作站先讀取健康與配置，不要無故重建。先停止 Dashboard 子程序、其他追蹤及消融工作（先完成或正常要求停止）。以下都在 repo 根目錄及同一 `edge` PowerShell：

```powershell
$env:MULTIEDGE_OV_PROFILE = "t2"
$env:MULTIEDGE_SOURCE_REUSE = "1"
$env:MULTIEDGE_RESOURCE_CACHE = "1"
$env:MULTIEDGE_RPC_KEEPALIVE = "0"
$env:MULTIEDGE_RPC_DIAGNOSTICS = "0"

$compose = @("-f","docker-compose.yml","-f","docker-compose.netem.yml","-f","docker-compose.monitor.yml","-f","docker-compose.reid.yml")

docker compose @compose config --services
docker compose @compose up -d --build --wait
if ($LASTEXITCODE -ne 0) { throw "Compose deployment failed" }
docker compose @compose ps
python scripts/network_emulation.py show
if ($LASTEXITCODE -ne 0) { throw "Cannot read network state" }
```

應有 edge-c007、edge-c006、edge-c009 三個 service。Compose 可能將 container name 自動命名為 `multiedge-cvt-edge-c007-1`，請用 **service** 搭配 `docker compose @compose exec -T edge-c007 ...`，不要硬寫 `docker exec edge-c007`。

正常展示的 c007/c006/c009 root qdisc 均為 `noqueue`。若是之前本專案刻意設定的 netem 10: 殘留，在 idle 狀態確認後可執行 `python scripts/network_emulation.py clear` 再 show。若出現未知 qdisc 不要替換或刪除。

### Model ready 與 compiled settings

Compose healthy 只保證 HTTP 健康，不證明模型已 warm up。在容器 idle、`edge` 環境執行：

```powershell
python -c "import sys;sys.path.insert(0,'scripts');from run_openvino_tuning import warm;warm()"
if ($LASTEXITCODE -ne 0) { throw "Edge Re-ID warmup failed" }
foreach ($camera in @("c007","c006","c009")) {
    docker compose @compose exec -T "edge-$camera" cat /tmp/multiedge_ov_compiled.json
    if ($LASTEXITCODE -ne 0) { throw "Missing compiled report: $camera" }
}
foreach ($port in @(8007,8006,8009)) {
    Invoke-RestMethod "http://127.0.0.1:$port/health"
}
```

確認各 Edge ready、effective threads=2、streams=1、precision float32，CPU quota 1 core、memory 512 MiB；目前部署的容器 env 設置需符合 P3，並非單憑 Shell 環境變數推測。若原有容器 env 不符、且已停止工作並保留證據，可用相同完整 Compose 組合及 P3 variables 執行 `docker compose @compose up -d --no-build --force-recreate --wait`，再 warm/readback；image 過舊才 build。不得夾帶 CPU ablation 的 override。

### Host 與 Edge 變數

| 變數 | 值 | 生效位置 |
|---|---|---|
| MULTIEDGE_SOURCE_REUSE | 1 | Dashboard Host / tracking child |
| MULTIEDGE_RESOURCE_CACHE | 1 | Compose 容器 |
| MULTIEDGE_OV_PROFILE | t2 | Compose 容器 |
| MULTIEDGE_RPC_KEEPALIVE | 0 | 本次正式部署關閉 |
| MULTIEDGE_RPC_DIAGNOSTICS | 0 | 本次正式部署關閉 |

切換 Host source reuse 的值需重啟 Dashboard 程序；切換容器 env 或 CPU quota 必須確定實際容器部署更新。不要在運行中的實驗變更任何一項。

## 5. 啟動與驗證

```powershell
# 同一個設定 P3 變數的 PowerShell
python scripts/run_dashboard.py
```

開啟 <http://127.0.0.1:8501>。3/3 online + ready 後使用 [Demo 指南](demo.md)。初次看不到 2026 年正式歷史 run 是正常現象；那些資料不在 source repo，需另行取得歷史結果原檔或執行自己的 Demo。

不使用 Dashboard 的命令列功能測試（先停止 Dashboard 及其他追蹤）：

```powershell
python scripts/track_multicam_online.py --adaptive --benchmark --start 145 --end 195 --offset7 0 --reid-interval 10 --adaptive-target both --camera-selection active --camera-model results/spatiotemporal/S02_train_000_130_official/camera_model.json --handoff-schedule predictive --predictive-policy v2
if ($LASTEXITCODE -ne 0) { throw "Tracking failed" }
```

CLI 不傳 `--web-preview` 即不產生 Web 預覽。未套用 netem 時不傳 bandwidth hint。正式對比不得用一次 Demo 時間；使用各階段指定 runners、完整 reference 和相同設定，見 [實驗結果](experiments.md)。

## 6. 常見排障

| 症狀 | 檢查與處理 |
|---|---|
| CUDA unavailable | Host PyTorch CUDA wheel、driver、Conda env；原碼要求 CUDA，不是自動 CPU fallback |
| No such container: edge-c007 | `docker compose @compose ps` 查看服務名，改用 Compose exec |
| compiled report 缺少 | 先核對容器 image/model mount，完成 Re-ID warmup；不要偽造報告 |
| /handoff/reuse-capability 不相容 | Host 與容器映像不同步，核對 Git 版本與容器 image，idle 後再 build |
| HTTP 502 / delivery unknown | 保存 decision log 與容器 logs，不要盲目重試 handoff；核對錯誤來源、模型、policy 與 deployment state |
| 只有勾選 Follow latest 才見畫面 | 本版預覽應與歷史 run 獨立；查目前 job_id、run_id、web preview enabled，不以歷史下拉選擇修補 |
| 頻寬欄 30 但顯示 unknown | 輸入欄不是已套用 qdisc；noqueue 的 hint 就是 unknown |
| netem unexpected option / 非 noqueue | 保留實際 `tc qdisc` 和 manifest，確認是否原修正版驗證器與 project-owned discipline，不移除未知規則 |
| 比較工具找不到 run | 確認完整 run path 與 final summary 存在，不以最新時間盲選、不分析 incomplete run |
| 切換歷史後 deployment 與歷史配置不同 | Current deployment 是現在容器狀態；歷史編譯報告若未保存應顯示 unavailable |

排障可讀 `docker compose @compose logs --tail 100 edge-c007` 和各 run 原始記錄；必要時 `docker compose @compose exec -T edge-c007 tail -n 5 /tmp/adaptive_live_decisions.jsonl`（若該 log 存在）。只在所有追蹤已結束後停止服務：`docker compose @compose down`。不要使用 `down -v`、`system prune`、刪除原始結果等非必要破壞性清理。
