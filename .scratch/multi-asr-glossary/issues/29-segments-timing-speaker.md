# 29: segments 補時間與說話者

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 30（需保存 speakers 對應）

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A3

## 驗收重點

- [x] `JobSegmentOut` 新增 start、end、speaker、display_name（皆可為 null）
- [x] display_name 依任務建單時保存的 speakers 對應解析
- [x] raw_asr 缺檔或格式錯誤時四欄皆為 null，不報錯
- [x] 更新 OpenAPI 契約
