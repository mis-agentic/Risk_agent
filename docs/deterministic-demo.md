# 零 token 測試路徑

現行 offline 與 AI 共用 SQLite、本地公司設定、3.0 格式、硬檢及直接送測。
舊版獨立固定流程不再是預設測試路線，避免測完後與 AI 流程接不起來。

~~~powershell
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m risk_agent demo
~~~

完整 demo 使用合成資料與固定時鐘：90% 退回 → 70% 升版通過 → 真正啟動 pytest 交接。
輸出 runtime_mode=OFFLINE、model_calls=0，沒有模型／ERP／MCP／法規網站連線。

自己給資料時：

~~~powershell
.venv/Scripts/python.exe -m risk_agent publish-rules --mode offline --output artifacts/local/policy.json
.venv/Scripts/python.exe scripts/build_v3_examples.py --policy-package artifacts/local/policy.json --output artifacts/local/review.json
.venv/Scripts/python.exe -m risk_agent review-and-dispatch --mode offline --input artifacts/local/review.json
~~~

每輪使用新輸出目錄，兩階段共用同一資料庫。中間指令是合成樣本產生器，不是最佳化求解器。
--mode demo 為 offline 相容別名；一般輸入不需 --erp-mode fixture。
若指定 --at 固定時鐘，發布、樣本產生與審查必須用同一時點。

AI 已發布的有效包也能直接 offline 審查，或用 --reuse-policy <id> 沿用編譯外規重發。
此模式不宣稱 AI 推理、不更新官方原文下載時間、不取得銀行執行權限。
完整共用流程見 [AI 與離線說明](ai-agent-guide.md)。
