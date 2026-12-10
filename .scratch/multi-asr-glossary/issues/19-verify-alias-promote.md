# 19: `meeting glossary verify-alias`／`promote`／`list --pending`

**What to build:** Q2 條件 (b)「人工確認」的入口。

**Blocked by:** 無（可與 17 平行）

**Status:** done

**決策來源：** 2026-12-11 grilling Q11。

## 規格
- `meeting glossary [--json] [--domain 資安] verify-alias ALIAS [--term 標準詞]`（`--json` 沿用既有慣例放在子指令前）：把別名 `is_verified` 設 1。同一別名對應多個詞條且未給 `--term` → exit 2 並列出候選。找不到 → exit 2。
- `meeting glossary promote TERM [--domain 資安] [--json]`：`candidate` → `active`；已是 active 時 no-op（exit 0、提示）；deprecated 或不存在 → exit 2。
- `meeting glossary list --pending [--domain]`：列出 `candidate` 詞條與 `is_verified=0` 的別名（含 source、occurrence_count）。
- Repo 新增 `verify_alias(term_id, alias_text)`、`set_term_status(term_id, status)`，SQLite 與 PG 都實作。
- 既有 `revoke` 不變。

## 驗收
- [x] verify-alias 後 `apply_verified_aliases` 會替換該別名
- [x] promote 後候選詞進 LLM 檢索（retrieval 只取 active）
- [x] 多詞條歧義 exit 2；不存在 exit 2
- [x] `list --pending` 只列待確認項目
- [x] README 詞庫管理小節更新
## 實作摘要（2026-12-11）

- `pipeline/glossary/repo.py`：GlossaryRepo ABC 新增 `verify_alias` 與 `set_term_status` 兩個抽象方法；`_SqliteGlossaryRepo` 與 `_PgGlossaryRepo` 皆實作。
  - `verify_alias`：直接 UPDATE `is_verified=1`；找不到別名 → `ValueError`。
  - `set_term_status`：允許 candidate/active → active/deprecated；deprecated 詞條不可重新啟用（`ValueError`）。
- `pipeline/glossary/cli.py`：
  - 新增 `_cmd_verify_alias`（消歧義邏輯：搜尋所有詞條的別名，若多筆且未給 `--term` → exit 2 列候選）。
  - 新增 `_cmd_promote`（呼叫 `set_term_status`，already-active → no-op exit 0；deprecated/不存在 → exit 2）。
  - 新增 `_cmd_list_pending`（candidate 詞條 + is_verified=0 別名，含 source、occurrence_count；尊重 `--domain`）。
  - `_cmd_list` 新增 `--pending` 旗標，轉發至 `_cmd_list_pending`。
  - `build_parser` 新增 `verify-alias`、`promote` 子指令，以及 `list --pending`。
  - `main` dispatch 新增 `"verify-alias"` 與 `"promote"`。
- `README.md`：「建立與管理」小節補充 `list --pending`、`verify-alias`、`promote` 使用範例。
- `tests/test_ticket19_verify_promote.py`：25 個新測試，4 個 PG 測試（MEETING_TEST_PG_URL 未設定時跳過），全部通過。

（2026-12-11 主線程：原 worktree 誤從 a6fc74e 開出，已 cherry-pick 到 feat/reference-eval-learn 並手動合併 README。）
