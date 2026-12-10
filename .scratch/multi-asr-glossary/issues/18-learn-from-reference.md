# 18: `meeting learn --reference`：從正確稿挖各引擎誤聽（方案 1）

**What to build:** 拿正確稿逐一比對每個引擎的原始稿，挖出誤聽別名寫入詞庫（先列未驗證），用本機觀察紀錄判斷自動升級，常見詞與兩字別名一律等人工。

**Blocked by:** 17（共用 `normalize_for_compare`）、19（`list` 待確認篩選；可平行，最後合併）

**Status:** done

**決策來源：** 2026-12-11 grilling Q2、Q3、Q7、Q8、Q9、Q12、Q15、Q16、Q17。

## 規格

### A. CLI
`meeting learn RAW_ASR.json --reference GOLD.txt [--json] [--glossary-url] [--jobs-db] [--domain 資安] [--verbatim/--terms-only]`
- 有 `--reference` 時，位置參數是 raw_asr.json；沒有時行為完全不變（軌道 B）。
- `--terms-only`：正確稿非逐字稿時，只收「專業詞層級」差異：差異片段音韻相近（沿用 learn 的相似度門檻），且 corrected 一側是詞庫已有詞，或含英文／數字。預設 `--verbatim`。

### B. 挖掘
- gold 與每個引擎串接文字都用 `normalize_for_compare` 後，逐引擎做字元 diff；重用 `refine_span`、12 字上限、贅詞、OpenCC 變體、`_is_safe_new_alias`、音韻相似度過濾。
- 對應到既有詞：`upsert_alias(..., source='reference_diff', is_verified=0)`（已存在的別名不降級）。
- 新詞：建 `candidate` 詞條（同 learn 現行規則）。

### C. 觀察紀錄（本機 jobs DB，新 migration `002_alias_observations.sql`）
`alias_observations(id, alias_text, canonical_term, domain_tag, recording_hash, engine, created_at, UNIQUE(alias_text, canonical_term, domain_tag, recording_hash, engine))`
- `recording_hash` = gold 正規化文字的 sha256（不存檔名與內文）。同一份 gold 重跑不重複計數（UNIQUE + INSERT OR IGNORE）。
- 每次 learn 後重算：同 recording_hash 下 distinct engine ≥ 2，**或** distinct recording_hash ≥ 2 → 候選升級。

### D. 自動升級守門（任一成立就不自動升級，留待人工 `verify-alias`）
1. 別名在常見詞詞典聯集內（見 E）。
2. 別名長度 ≤ 2 字。
3. 詞典無法取得（下載失敗、雜湊不符）。
升級 = 把該別名 `is_verified` 設為 1。報告列出 `promoted` 與 `pending`（含原因：common_word / too_short / dict_unavailable / not_enough_observations）。

### E. 常見詞詞典 `pipeline/glossary/common_words.py`
- 來源（MIT）：`fxsjy/jieba` `extra_dict/dict.txt.big` 與 `ldkrsi/jieba-zh_TW` `jieba/dict.txt`，**固定 commit URL + sha256**。
- 首次使用下載到 `~/.cache/meeting_stt/dicts/`（可用 `MEETING_DICT_DIR` 覆寫）；只讀每行第一欄建 set，取聯集；不安裝 jieba 套件。
- `is_common_word(text) -> bool | None`：查詢前 s2twp 正規化並同時查原字；詞典不可用回傳 None（呼叫端視同不升級）。
- 測試不連網：以 fixture 詞典檔（`MEETING_DICT_DIR` 指向 tmp）測試；下載函式可注入。
- README 註明來源與授權。

## 驗收
- [x] 兩個引擎都把「資安署」聽成「治安署」→ 別名自動升級（治安署不是常見詞、3 字）
- [x] 只有一個引擎、一份 gold → 列為 pending(not_enough_observations)
- [x] 「治安」→「資安」即使多引擎也 pending(common_word 或 too_short)
- [x] 同一份 gold 重跑：觀察數不變、無重複升級
- [x] 詞典下載失敗 → pending(dict_unavailable)，其餘照常寫入未驗證別名
- [x] `--terms-only` 過濾口語改寫
- [x] 無 `--reference` 的既有 learn 測試全數通過

## 實作摘要

新增檔案：
- `pipeline/glossary/migrations/local/002_alias_observations.sql`：`alias_observations` 表，UNIQUE(alias_text, canonical_term, domain_tag, recording_hash, engine)，INSERT OR IGNORE 語意。
- `pipeline/glossary/common_words.py`：下載 jieba 兩個固定 commit 詞典，驗證 sha256，建常見詞 set；`is_common_word(text) -> bool | None`；下載器可注入，測試不連網。

修改檔案：
- `pipeline/glossary/repo.py`：`JobRepo` 新增 `add_alias_observation` / `count_alias_observations` 抽象方法；`_SqliteJobRepo` 實作（使用 002 migration）。
- `pipeline/glossary/learn.py`：新增 `ReferenceLearnReport`、`PromotedAlias`、`PendingAlias` 資料結構；`run_learn_from_reference` 函式（逐引擎 diff + 自動升級判斷）。
- `pipeline/cli/__init__.py`：`_build_learn_parser` 加入 `--reference` / `--terms-only` 旗標，位置參數改名為 `input_path`；`_run_learn` 新增 `--reference` 分支（呼叫 `run_learn_from_reference`）。
- `README.md`：新增「用正確稿學習（--reference）」章節，含守門規則與詞典說明。
- `CLAUDE.md`：Commands 新增 `meeting learn ... --reference` 範例行。

測試：`tests/test_ticket18_learn_reference.py`（19 個新測試，全數通過）。

## 固定來源（2026-12-11 查得）
| 檔案 | URL | sha256 | 大小 |
|---|---|---|---|
| dict.txt.big | `https://raw.githubusercontent.com/fxsjy/jieba/67fa2e36e72f69d9134b8a1037b83fbb070b9775/extra_dict/dict.txt.big` | `b16011275c42955ccd81fc1adecc93a59dbb7926af69d93fc95d4943d40f6aad` | 8,583,143 |
| jieba-zh_TW dict.txt | `https://raw.githubusercontent.com/ldkrsi/jieba-zh_TW/38694b9d6d306f1338351a97f2ef942ba6759e75/jieba/dict.txt` | `72250ef62afd80f56044befbcaaa39a8450c4efbf61ca1f70f45cc92fb654ac5` | 4,154,480 |

**主線程審查修正（2026-12-11）：** 已驗證別名（人工種子或先前已升級）不再重複列入 promoted／pending；被過濾掉的配對不再替後續引擎寫觀察紀錄；移除吞掉例外的 try/except；補 3 個回歸測試（重跑不重複升級、兩份不同正確稿各一引擎即升級、種子已驗證別名不列出）。真實詞典端到端：治安署、自通系統 自動升級，治安 pending(too_short)。
