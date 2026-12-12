# 29: segments 補時間與說話者

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** 30（需保存 speakers 對應）

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A3

## 驗收重點

- [ ] `JobSegmentOut` 新增 start、end、speaker、display_name（皆可為 null）
- [ ] display_name 依任務建單時保存的 speakers 對應解析
- [ ] raw_asr 缺檔或格式錯誤時四欄皆為 null，不報錯
- [ ] 更新 OpenAPI 契約
