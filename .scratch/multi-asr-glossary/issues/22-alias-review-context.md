# 22 — 待審別名審查檔附前後 10 秒上下文

Status: done

## 背景
審查待審別名時只看得到字詞本身，無法判斷是否真的是誤聽。使用者要求附上原始轉錄前後 10 秒的內容。

## 完成項目
- [x] `pipeline/glossary/review.py`：找出現位置（略過標點、可跨段落、words 轉繁後對齊）、引擎上下文 ±10 秒、正確稿 SRT 上下文（在 ±180 秒內找文字最像的區段，容忍正確稿時間軸偏移）、產生／解析審查檔
- [x] `meeting learn --reference` 有待審時寫 `<stem>_alias_review.md`（不覆蓋；`--review-output` 可指定）；`--json` 只回 `review_path`，不含上下文
- [x] `meeting glossary apply-review FILE`：勾選設為已驗證；右側改成其他既有詞條則改掛；不存在的詞條略過並 exit 1
- [x] `.gitignore` 加 `*_alias_review.md`；README、CLAUDE.md 更新
- [x] 測試 `tests/test_ticket22_alias_review.py`（14 項）

## 真實資料驗證
32 筆待審、56 處上下文全部找到並標示；抽查正確稿區段與誤聽處內容對得上。
