# 最終驗收與交接

[返回 README](../../README.md) · [正式實驗](experiments.md) · [部署](deployment.md) · [Demo](demo.md)

## Stage 5.5a 已完成的驗收

驗收 Run `20261217_181131`，Job `20261217_181129_72dd435a`，依原始 `acceptance_summary.json` 和 Stage 5.4 `provenance.json` 核對。見精簡 [evidence.json](evidence.json)；此索引僅保存來源 hash、實際計數與檢查結果，不取代原始最終驗收檔。

| 項目 | 結果 |
|---|---|
| 自動回歸測試 | 31/31，exit_code 0 |
| 核心 fingerprint | 與凍結 Stage 5.3d 核心一致 |
| 實驗矩陣驗證 | 4/4，16+16+12+12=56 runs |
| Deployment preflight | PASS，三節點 Ready |
| Demo API observer | PASS，三鏡頭各觀測 54 張不同影格 |
| 歷史查詢與 live job binding | PASS |
| Demo 結束後 | Compiled report、deployment view、network 前後一致；三個節點 failed/queue/active inference 皆 0 |
| Browser 手動驗收 | 使用者逐項確認符合 Stage 5.5a 驗收清單，未回報其他異常 |

自動驗收原始 JSON 中 manual_browser_checks 為 pending user confirmation，這是預期設計；人員在專案對話中已確認通過。此文件與 evidence 索引記錄該回報，不修改原始 JSON 或聲稱自動 observer 驗證了瀏覽器 DOM。

### 追蹤 Demo

| 指標 | 值 |
|---|---:|
| Frames | 1502 |
| Handoff / Accepted | 250 / 250 |
| Source Re-ID | 130 |
| Embedding reuse hits | 120 |
| Target local Re-ID | 917 |
| Edge HTTP body | 741,365 B |
| Resource snapshot cache hits | 114 |
| Total resource fetches | 386 |
| Web preview | ON |

驗收是功能流程，不是 preview-off benchmark；不從此 run 推導新 GT 恢復結果、不宣稱新性能改善率。報告足以確認本機驗收流程，但不是新工作站已驗收、實體多裝置部署或獨立泛化證明。

來源資訊：
- 原始驗收報告記錄的 HEAD = `14384978cdba6ab66715981ef371fbea62207ebf`（執行驗收時的 HEAD，當時 Stage 5.5a 檔案已 stage，並非後續 push 的 commit/tag）。
- 核心 fingerprint = `0c71a051de6b5f1ce6c65225db81ff7cda2e178fad9d59e3da2c646055f98455`。
- 驗收當下含新增驗收／彙整 scripts 的 fingerprint、模型／影片 hash、矩陣及摘要 hash 在 [evidence.json](evidence.json)。
- Stage 5.5b 僅 README 與 docs/final 文檔，不修改 `src/`、`scripts/`、Dockerfiles、Dashboard 或研究模型。

## 文件完成後的最小檢查

對已驗收工作站，本次不重跑 31 個測試或 56 個正式實驗；在 Git 確認只改文件，必要時可執行新增的 Stage 5.5a synthetic smoke test：

```powershell
git status --short
git diff --stat
git diff --check
python scripts/smoke_test_final_acceptance.py
if ($LASTEXITCODE -ne 0) { throw "Synthetic acceptance smoke test failed" }
```

Stage 5.5a full runner 及四階段原正式實驗 runners 對原 branch/source fingerprint/inputs/manifest 有專門的驗證前置條件；不要在 main、不同檔案狀態、新機器或缺少原始 evidence 時硬套 exact test，亦不要變更原 gate。完整 acceptance runner 說明參見 [final_acceptance.md](../final_acceptance.md)。新工作站需依 [部署指南](deployment.md) 先完成環境檢查、warmup 和一次功能 Demo；是否可重現正式數值另外核對原證據及配置。

## 正式交接清單

Git source 和大檔 evidence 分開管理。

| 分類 | 應保留／提供給組員 |
|---|---|
| Source | 此次已驗收 integration branch、完整 Git history、後續正式 release commit |
| Host environment | 已驗收 `edge` 的 environment export、pip freeze、GPU/driver 記錄（清理私人資訊後分享） |
| Edge deployment | Compose 檔、Dockerfile、requirements、原驗收 3 個實際 compiled records 與 image ID；同版本 build 結果不保證 image bytes 相同 |
| Inputs | 取得合法使用權的 CityFlowV2 S02 三 AVI、GT、timestamp、凍結 YOLO11n 和 Re-ID ONNX、camera_model、fixed GT opportunities |
| Experiments | 四個原始 matrix 目錄、分析目錄、全部 56 個原 run 及相關 raw event/log/GT 評估、五階段結果來源 |
| Stage 5.4 | 本機正式 final_report 資料夾（Markdown、CSV、圖表、4/4 provenance） |
| Stage 5.5a | 原始 acceptance_summary、regression_logs 及 Demo run 資料夾 |
| Demo | 設定、正常流程及已完成結果備份，區分真實 live 與靜態 fallback |
| 授權 | 資料和模型來源、使用及再分享權限由原持有人確認 |

Evidence 路徑以 [evidence.json](evidence.json) 為索引；矩陣和 summary 相對於 `results/performance_profiling`。不要將本機絕對路徑、完整資料集、模型、未清理私人配置與全部 results 直接 commit。建議另以團隊有存取權的共享儲存位置交接，保存 SHA-256。別只複製彙整 CSV，原矩陣與 raw run 才能支撐重現。

## 交付前仍需確認的事項（下一階段）

- 組員以新 checkout 查閱 README，取得正確 assets 與可用 Host 環境，執行基本部署／功能 Demo；尚未宣稱 teammate 的機器已重現。
- 使用 Git ancestry / diff 查核，確保 integration branch 包含兩條原 feature branch 成果，沒有用較舊 main 覆蓋新版本。
- 合併 main 與打 tag 之前確認分支乾淨、remote 最新、沒有未提交的本機修改；不要 force-push 或刪除 feature branch。
- 合併到 main 後確認正式 commit、文件連結、執行方式及原始證據的存取路徑；將此 commit 與驗收 fingerprint 的關係納入 release note。未完成以上操作前，不在文件標註虛構 release hash 或 tag。
