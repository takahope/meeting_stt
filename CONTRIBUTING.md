# 參與 MeetingSTT

歡迎提出議題或 Pull Request。請使用繁體中文撰寫使用者介面、註解和操作說明。提交自有貢獻時，請確認有權依本專案 MIT 條款提供。引用其他專案須保留原授權和來源。

請用合成資料重現問題，勿提交錄音、逐字稿、聲紋、金鑰或個人設定。安全問題請依 SECURITY.md 處理。

1. 以 Python 3.12 建立虛擬環境，執行 `pip install -e ".[dev,desktop,win-cloud]"` 和 `pytest -q`。
2. 前端使用 Node.js 20.19 以上相容版本，在 web 執行 `npm ci && npm test && npm run build`。
3. 新增交付套件時，核對版本、版權、授權文件和來源，更新 licenses 的審查清單及適用測試。請勿為通過 CI 而直接接受未知條款。
