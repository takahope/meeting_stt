# 19: `meeting glossary verify-alias`／`promote`／`list --pending`

**What to build:** Q2 條件 (b)「人工確認」的入口。

**Blocked by:** 無（可與 17 平行）

**Status:** open

**決策來源：** 2026-12-11 grilling Q11。

## 規格
- `meeting glossary verify-alias ALIAS [--term 標準詞] [--domain 資安] [--json]`：把別名 `is_verified` 設 1。同一別名對應多個詞條且未給 `--term` → exit 2 並列出候選。找不到 → exit 2。
- `meeting glossary promote TERM [--domain 資安] [--json]`：`candidate` → `active`；已是 active 時 no-op（exit 0、提示）；deprecated 或不存在 → exit 2。
- `meeting glossary list --pending [--domain]`：列出 `candidate` 詞條與 `is_verified=0` 的別名（含 source、occurrence_count）。
- Repo 新增 `verify_alias(term_id, alias_text)`、`set_term_status(term_id, status)`，SQLite 與 PG 都實作。
- 既有 `revoke` 不變。

## 驗收
- [ ] verify-alias 後 `apply_verified_aliases` 會替換該別名
- [ ] promote 後候選詞進 LLM 檢索（retrieval 只取 active）
- [ ] 多詞條歧義 exit 2；不存在 exit 2
- [ ] `list --pending` 只列待確認項目
- [ ] README 詞庫管理小節更新
