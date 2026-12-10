# 14: M5：`meeting learn` 軌道 B 人工回寫

**What to build:** 解析人工修改後的 `_transcript.md`，依 Segment 對齊 LLM 校正稿做 diff，過濾長度與贅詞，寫入已驗證別名或新增 candidate 標準詞，`priority_weight+0.5`。

**Blocked by:** 12

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §9.3、code_artifact §4.2；用語依 `GLOSSARY.md`。

- [x] 人工糾正新詞測試：「搜艾西」→ `SoIC` 自動建檔並建立已驗證別名
- [x] 跨次演進測試：下次 `export-prompts` 含 `SoIC`，初稿出現「搜艾西」時規則式替換直接改對
- [x] > 12 字的改寫與贅詞修改不寫入詞庫

## 實作摘要（2026-12-10）

**任務連結設計**：`export_transcript_md` 可選嵌入 `<!-- meeting-job: <uuid> -->` HTML 注釋（不影響 Markdown 渲染）；`meeting learn` 優先讀此注釋，次以 `--job-id` 覆寫，最後嘗試以 `transcript_path` 欄位反查 JobRepo。

**對齊方式**：拼接 LLM Segment 文字（依 segment_id 升序）與逐字稿段落文字，做字元級 `difflib.SequenceMatcher` diff，只擷取 `replace` opcode 配對。已知限制：跨段落邊界的改寫可能無法精確歸戶至正確 Segment，segment_id 歸戶為近似值。

**過濾規則**：(1) 純標點/空白；(2) corrected_span > 12 字；(3) wrong_span 為贅詞（嗯/啊/那個/就是等）；(4) OpenCC 繁簡變體；(5) wrong_span 為空。

**規格明確化**：`candidate` 詞條的 `is_verified=1` 別名應立即生效於規則式替換與 Stage 1 注入（spec §9.3「已驗證別名進 Stage 1 排序與規則式替換」），已更新 `replace.py` `_load_from_repo` 同時載入 `active` 與 `candidate` 狀態詞條。

**新增檔案/改動**：
- `pipeline/glossary/learn.py`（新建）：核心邏輯
- `pipeline/glossary/repo.py`：`GlossaryRepo.bump_priority_weight`；`JobRepo.update_final_text` / `find_job_by_transcript` / `update_transcript_path`
- `pipeline/exporters.py`：`export_transcript_md` 加 `job_id` 參數
- `pipeline/cli/__init__.py`：`meeting learn` 子指令；`_run_import_raw` 寫入 `transcript_path` 並傳 `job_id` 給 `export_transcript_md`
- `pipeline/glossary/replace.py`：`_load_from_repo` 同時載入 `candidate` 詞條別名
- `tests/test_glossary_learn.py`（新建）：19 項測試（全部通過）
