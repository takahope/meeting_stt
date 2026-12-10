# LLM 步驟可插拔，以隱私開關取代「只有總結上雲」

ADR 0001 的前提是「只有總結步驟上雲」。2026-12-10 起管線新增 LLM 逐段融合校正，它同樣要讀完整逐字稿，若沿用 agy 就會讓上雲範圍擴大到校正。同時專案要讓人與 AI agent 共用，且 Colab 被定位為不呼叫外部服務的 GPU 工人。

因此改為：所有 LLM 步驟（校正、總結）透過 Provider 轉接層呼叫，Provider 自帶 `local`／`cloud` 標記（agy、`claude -p`、`codex exec`、外部 API 為 cloud；本機或 Colab VM 上的 llama-server、程式內載入模型為 local）；另設 `privacy = local-only | allow-cloud` 開關，`local-only` 時選到 cloud Provider 一律在處理前拒絕。Mac 預設仍為 `agy` + `allow-cloud`（延續 ADR 0001 的機構政策），Colab 固定 `local-only`。機密會議改用 `--local-only`，取代原先「`--no-summary` 等於不連線」的用法；`--no-summary` 保留為單純跳過總結。

共用的詞庫 PostgreSQL 只存詞彙與統計，不存會議內容，因此不受此開關影響。
