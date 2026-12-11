# 17: 正確稿量測：文字正規化 + `meeting eval`

**What to build:** 以一份人工確認的正確逐字稿（gold）為基準，量測各階段的專業詞命中率（主要指標）與字錯率（CER，輔助），並列出規則替換的「誤改」筆數。

**Blocked by:** 無（從 master 開始）

**Status:** done

**決策來源：** 2026-12-11 grilling Q1、Q5、Q6、Q10、Q13、Q17。

## 規格

### A. 正規化 `pipeline/glossary/normalize.py`
`normalize_for_compare(text: str) -> str`，量測與 ticket 18 的 diff **共用**：
1. 去掉說話者標籤與時間戳記：`**[HH:MM:SS,mmm - HH:MM:SS,mmm] [名稱]**` 段落標題（沿用 `learn._PARAGRAPH_HEADER_RE`）、SRT 時間行與序號、行首 `[SPEAKER_00]`／`王經理：` 類標籤、`<!-- ... -->` 注釋。
2. OpenCC `s2twp`。
3. 全形英數 → 半形（NFKC 只套用在英數，不動中文標點以外的字），英文轉小寫。
4. 去掉所有標點（Unicode 類別 P*、S*）與空白。

### B. 量測 `pipeline/eval.py`
- 輸入：`raw_asr.json`（`pipeline.raw_asr.read_raw_asr`）、gold 文字、可選 LLM 校正稿、可選詞庫 repo。
- 階段：
  - `raw:<engine>`：每個引擎的段落文字依 segment_id 串接。
  - `rule:<engine>`：對每段先 `apply_verified_aliases`（用詞庫 repo）再串接。
  - `llm`：LLM 校正稿。來源依序：`--transcript X_transcript.md`（用 `learn.parse_transcript_paragraphs`）、`--job-id`（jobs DB `llm_corrected_text`）。皆無則略過此階段。
- 指標（全部在正規化後計算）：
  - `cer`：字元級 Levenshtein / len(gold)。
  - 專業詞命中率：取詞庫中（`active`+`candidate`，該 domain）**出現在正規化 gold 內**的標準詞，計 gold 出現次數 N；某階段命中數 = 該階段文字中該詞出現次數 min(N, 實際次數) 之和；`term_hit_rate = 命中/總數`。
  - `missed_terms`：每個漏掉的詞列 `{term, expected, found, misheard: [...]}`，`misheard` 為以字元對齊（difflib）找到 gold 中該詞位置對應的假設文字片段（≤12 字，最多 5 個不重複）。
  - `rule_overcorrections`（僅 `rule:*`）：規則替換紀錄中，被替換的原文在 gold 對齊位置**本來就一樣**（也就是原本是對的、被改錯）的筆數，並列 `{alias, canonical, context}`，context ≤12 字。
- 報告只含數字與 ≤12 字片段，**不得含整段文字**（Q10）。

### C. CLI `meeting eval`
`meeting eval RAW_ASR.json --reference GOLD.txt [--transcript X_transcript.md | --job-id UUID] [--glossary-url URL] [--jobs-db PATH] [--domain 資安] [--json] [--output PATH]`
- 預設把報告 JSON 寫到 raw_asr.json 同目錄 `<stem>_eval.json`，存在就用 `_eval_N.json`（不覆寫）；`--output` 可指定。
- `--json`：stdout 只印一個 JSON（含報告路徑）；否則印人看的表格（各階段 CER、命中率）。
- 參數錯誤／檔案不存在 → exit 2，且不寫任何檔案。
- `.gitignore` 加 `*_eval.json`、`*_eval_*.json`。

## 驗收
- [x] 正規化：簡繁、標點、全形、大小寫、說話者標籤、時間戳記測試
- [x] 命中率／CER／missed_terms 以假 raw_asr + 小詞庫測試（含「治安署」→「資安署」案例）
- [x] rule_overcorrections：gold 真的寫「治安」，而詞庫有已驗證別名 治安→資安 時計 1 筆
- [x] 報告不含任何 >12 字的連續原文（測試掃描）
- [x] CLI：exit 2 不寫檔、不覆寫、`--json` 單一物件
- [x] README 新增「用正確稿量測」小節；CLAUDE.md Commands 加一行

## 實作摘要

- `pipeline/glossary/normalize.py`：`normalize_for_compare(text)` — 去除段落標題、SRT 控制行、說話者標籤、HTML 注釋；OpenCC s2twp；全形英數轉半形；去除所有標點與空白。
- `pipeline/eval.py`：`run_eval(raw_asr, gold_text, ...)` — 各引擎 raw/rule 兩個階段，可選 llm 階段；CER 以 difflib.SequenceMatcher 近似值計算；term_hit_rate 以詞庫 active+candidate 詞計算；missed_terms 與 rule_overcorrections 均 ≤12 字片段。`allocate_eval_path` 防覆寫路徑分配。
- `pipeline/cli/__init__.py`：新增 `meeting eval` 子指令（`_build_eval_parser` / `_run_eval`）；必填 `--reference`；exit 2 在寫檔前。
- `tests/test_ticket17_eval.py`：覆蓋正規化、CER、命中率、誤改、報告安全掃描、CLI 7 個驗收場景。
- `.gitignore`：加入 `*_eval.json`、`*_eval_*.json`。
- `README.md`：在「學習修正」段落後新增「用正確稿量測」小節。
- `CLAUDE.md`：Commands 區塊加入 `meeting eval` 一行。

**主線程審查修正（2026-12-11）：** (1) 規則誤改改為整份串接後只對齊一次（原本逐段對整份 gold，短片段會對到錯位置）；(2) 行首說話者標籤限 1–6 字，避免刪掉「今年的工作目標是：」這類句子；(3) 實測發現：正式流程的規則式替換作用在引擎原文上，Cohere／Qwen3 的簡體輸出（如「速发部」）比不到繁體別名，eval 的 `rule:*` 如實反映此行為，留待方案 2 討論。
