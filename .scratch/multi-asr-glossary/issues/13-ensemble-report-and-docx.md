# 13: M4：引擎比對報告與 docx

**What to build:** 程式統計的 `_ensemble_report.md`（各 Engine 成功率、耗時、被校正比例、命中詞、新增別名、退回批次、`[?]` 數）；`--docx` 以 pypandoc_binary 轉檔。

**Blocked by:** 11

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §11；用語依 `GLOSSARY.md`。

- [x] 報告內容完全由資料計算，相同輸入產生相同報告
- [x] `--docx` 對每份 Markdown 輸出各產生一份 docx，且納入防覆寫判斷

**實作摘要：**
- `pipeline/ensemble_report.py`：`build_ensemble_report()` 純函式，確定性輸出
- `pipeline/outputs.py`：`OutputSet` 新增 `ensemble_report`、`transcript_docx`、`summary_docx`、`ensemble_report_docx`；`allocate_output_set` 防覆寫判斷涵蓋全部路徑
- `pipeline/cli/__init__.py`：`_run_import_raw` 連線 `apply_verified_aliases`→`fuse_raw_asr`→`apply_track_a`→`build_ensemble_report`；`_run_transcribe` 透傳新旗標；新增 `--correction-llm`、`--glossary-url`、`--jobs-db`、`--domain`、`--no-correction`、`--docx`；`resolve_correction_llm_args` 處理隱私檢查（exit 2 在輸出目錄建立前）
- `pipeline/config.py`：`Config` 新增 `glossary_url`、`jobs_db`、`domain`
- `pyproject.toml`：新增 `docx = ["pypandoc_binary>=1.13"]` extra
- `tests/test_ticket13.py`：22 個測試（Part A 融合連線 9 + Part B ensemble_report 8 + Part C docx 3 + config 1）
