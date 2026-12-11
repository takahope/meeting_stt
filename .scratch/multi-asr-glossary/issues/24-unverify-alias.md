# 24 — unverify-alias 取消別名驗證

Status: done

## 背景
審查時確認的「自然 → 資安」在真實會議造成 12 處誤改（自然人、自然語言），需要能撤回已驗證別名。

## 完成項目
- [x] `GlossaryRepo.unverify_alias`（SQLite、PostgreSQL）
- [x] `meeting glossary unverify-alias ALIAS [--term]`，找不到 exit 2，`--json` 輸出 `is_verified: 0`
- [x] 取消後規則替換不再使用；別名保留供日後參考
- [x] 測試 `tests/test_ticket24_unverify_alias.py`
