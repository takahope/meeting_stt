# 20: 引擎輸出讀入時統一轉繁體（s2tw）

**What to build:** Cohere／Qwen3 輸出簡體，使繁體別名的規則式替換與 LLM 候選詞精確別名比對失效。讀取 `raw_asr.json` 時把各引擎 `text` 以 OpenCC `s2tw`（只轉字形、不換詞）轉成繁體。

**Blocked by:** 17、18

**Status:** done

**決策來源：** 2026-12-11 使用者同意建議。

## 規格
- 轉換點：`pipeline/raw_asr.read_raw_asr`（Mac transcribe、Colab import-raw、eval、learn、review API 全部經過）。`raw_asr.json` 檔案保留引擎原始輸出。
- 只轉 `RawEngineResult.text`；**不轉** `words`（逐字時間戳記；timing 對齊時自行轉換）。
- 只在 `language` 為 `zh` 或 `zh-*` 時轉換（日文漢字等不得被改）。
- 用 `s2tw` 而非 `s2twp`：`数据中心`→`數據中心`（不改成「資料中心」）、`信息安全`→`信息安全`（`s2twp` 會錯轉成「資訊保安」）。
- 同步把比對用的正規化改為 `s2tw`：`pipeline/glossary/normalize.py`、`pipeline/timing.py` 對齊、`pipeline/fusion.py` engine_votes。
- 不改：`learn._is_opencc_variant`（用 `s2twp` 判斷大陸／台灣用語差異並跳過，保留）、`common_words`（查詢時兩種形式都查）、舊流程 `pipeline/text.py`。

## 驗收
- [x] read_raw_asr：zh 簡體 text 轉繁、words 不變、檔案內容不變
- [x] language=en／ja 不轉
- [x] s2tw 不換詞（数据中心、信息安全）
- [x] 規則式替換對 Qwen3 簡體輸出生效（速发部 → 數發部）
- [x] normalize_for_compare 不再把「信息安全」轉成「資訊保安」

## 實作摘要（2026-12-11）
- `pipeline/text.py` 新增 `to_traditional_chars`（s2tw）；`read_raw_asr` 在中文時轉換各引擎 text（words 不轉）。
- `normalize.py`、`timing.py`、`fusion.py` 改用 s2tw；spec §5 同步更新（原規格寫 s2twp 但 Cohere／Qwen3 實際未轉）。
- `tests/test_ticket20_traditional.py` 6 項；全套 637 passed。
