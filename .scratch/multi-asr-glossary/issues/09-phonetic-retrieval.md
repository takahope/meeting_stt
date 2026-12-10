# 09: M3：拼音檢索與護欄

**What to build:** `retrieve_glossary_candidates`：別名精確匹配 + 無調號拼音滑動視窗；英文字母發音映射；單字詞保護；Top-K 25、上限 30；僅 zh 啟用。

**Blocked by:** 08

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §8.1、code_artifact §4.3；用語依 `GLOSSARY.md`。

- [x] 冷啟動測試：詞庫只有 `CPO`（拼音含 xipiou），初稿「西批歐」可召回
- [x] 1 個中文字或 ≤ 2 個英文字母的詞不做模糊匹配
- [x] 未驗證別名可進候選清單（但不觸發替換，見 ticket 10）
