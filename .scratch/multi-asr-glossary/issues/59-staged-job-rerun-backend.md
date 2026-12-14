# 59: 三階段任務重跑與會議總結重新生成後端（`/rerun` 階段覆寫、舊任務補齊、來源追溯、`/summarize` `force` 與 `can_resummarize`）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-14-staged-job-rerun-design.md`

## 驗收重點

- [x] **擴充 `POST /api/v1/jobs/{job_id}/rerun`（`pipeline/review_api.py`）**：
  - 新增選填 `RerunJobRequest` Pydantic 模型（`body: RerunJobRequest | None = Body(default=None)`）：包含 `stage: Literal["from_audio", "from_fusion"] | None = None` 及覆寫欄位（`engines`、`timing_engine`、`engine_concurrency`、`diarization`、`speakers`、`language`、`engine_languages`、`domain`、`correction_llm`、`summary_llm`、`no_correction`、`no_summary`、`docx`、`local_only`）。未傳 body 時維持 100% 向後相容，沿用原任務類型與參數。
  - **缺歷史 `request_params` 舊任務降級補齊**：若原任務 `request_params` 為空／無值（非 JSON 損毀），以任務 `domain_tag`／`kind` 與系統設定展開預設基底，不再回 `409`；僅 JSON 格式損毀時回 `409`。
  - **`stage="from_audio"`**：僅限原任務 `kind == "recording"` 且音訊檔存在（否則 `409`）並通過 macOS 環境檢查（`503`），複製音訊建新 `kind="recording"` 任務從頭執行轉錄＋融合＋總結。
  - **`stage="from_fusion"`**：僅檢查磁碟 `raw_asr_path` 存在（即使錄音任務已執行「清除錄音」仍可執行，無 `raw_asr.json` 回 `409`）；僅複製 `raw_asr.json` 至新任務目錄（不複製大型音訊檔），建立 `kind="raw_asr"` 新任務，保留原 `title` 與 `audio_duration_sec`；驗證覆寫的 `timing_engine` 存在於 `raw_asr.json` 之引擎內（否則 `400`），跳過 ASR 直接執行詞庫檢索、LLM 融合校正與選填總結。
  - **跨階段參數驗證與清除覆寫語意**：驗證 `engines` 非空合法、`timing_engine` 在 `engines` 內、`engine_concurrency > 0`、`diarization` 合法、`engine_languages` 合法（拒絕 `cohere="auto"`）、`domain` 通過 `validate_domain_name()`（並自動登記或相容）、`local_only` / `local-only` 下禁止雲端 LLM Provider（含由全域預設繼承解析出之雲端模型）；正確區分欄位未傳（繼承原任務）與顯式設為空字串 `""`（清掉原任務個別模型覆寫、改跟隨目前系統設定）。
  - **標題與來源追溯**：新任務保留原 `title` 不加後綴，並於寫入新任務之 `request_params` JSON 加入 `parent_job_id` 與 `rerun_stage`（`"from_audio"` 或 `"from_fusion"`）。
- [x] **擴充 `POST /api/v1/jobs/{job_id}/summarize` 與 `JobOut`（`pipeline/review_api.py`）**：
  - `SummarizeJobRequest` 新增 `force: bool = False`。`force=False` 時維持原有已有總結回 `409` 防護；`force=True` 時允許對已有總結的已完成／已審閱本機任務重產，透過 `summary_path_for()` 寫出遞增 `_summary_N.md`（不覆寫舊檔；同時依 `docx` 旗標寫出對應 `.docx`），並確認 `GET /api/v1/jobs/{id}/files/summary` 自動回傳最新版本。已有總結排隊／執行中時一律維持 `409`。
  - `JobOut` 保留原有 `can_summarize`／`summarize_disabled_reason` 語意不變，並新增 `can_resummarize: bool` 與 `resummarize_disabled_reason: str | None`。
- [x] **OpenAPI 與前端型別契約同步（`docs/api/openapi.json`、`web/src/api/schema.d.ts`）**：
  - 重新匯出 `docs/api/openapi.json` 並執行 `npm --prefix web run gen:api` 更新 `web/src/api/schema.d.ts`。
- [x] **後端測試覆蓋**：
  - `tests/test_review_api_v2_jobs.py` / `tests/test_review_api_v2_recording.py`：無 body 向後相容、`from_audio` 與 `from_fusion` 參數覆寫、已刪錄音仍可 `from_fusion`、不複製音訊檔、`parent_job_id` + `rerun_stage`、原標題無後綴、缺 `request_params` 舊任務成功降級補齊重跑、各驗證錯誤（400/409/503）。
  - `tests/test_review_api_v2_summarize.py`：`force=False` 409 防護與 `force=True` 寫出 `_summary_2.md`（舊 `_summary.md` 完整保留且 `GET /files/summary` 回傳新版）、併發 409 與 `JobOut.can_resummarize` 檢查。
  - `tests/test_review_api_v2_contract.py` 與 `web/src/api/__tests__/schema-sync.test.ts` 全數通過。

## 實作備註

- `pipeline/review_api.py` 新增 `RerunJobRequest` 與 `SummarizeJobRequest.force`、`JobOut.can_resummarize`／`resummarize_disabled_reason`；`rerun_job` 透過 `body.model_fields_set` 區分繼承 vs 顯式清除覆寫，`from_fusion` 僅複製 `raw_asr.json`、驗證 `timing_engine` 在 `raw_asr` 引擎清單內，缺歷史 `request_params` 舊任務自動補齊基底，新任務保留原標題並於 `request_params` 寫入 `parent_job_id` 與 `rerun_stage`。
- `docs/api/openapi.json` 與 `web/src/api/schema.d.ts` 已重新生成同步。
- worktree 內全量驗證：`.venv/bin/python -m pytest -m "not mac" -q` → **1194 passed, 17 skipped, 5 deselected**；`schema-sync.test.ts` → **1 passed**。
- 雙軸 Code Review 後補齊 `rerun_job` 於 `local-only` + `no_summary=False` + 未設 `summary_llm` 同步回 `400`、`from_fusion` 寫入 `engines`、共用 `_validate_mac_engines` 與 `_validate_llm_specs_and_privacy` 去重，並維持 `local_only=true` 錯誤字串相容；整合後全量 `.venv/bin/pytest -m "not mac" -q` → **1194 passed, 17 skipped, 5 deselected**。
