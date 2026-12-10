# 00: 保護公開 repo

**What to build:** 在公開 repo 中阻止會議內容與金鑰外洩。

**Blocked by:** None

**Status:** done（2026-12-10）

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §2 隱私邊界；用語依 `GLOSSARY.md`。

- [x] `.gitignore`：`colab/` 只追蹤 `stt.ipynb`、`prompt.md`；忽略 `*.docx`、`~$*`、`.DS_Store`
- [x] notebook 清除輸出結果與 widgets 狀態、移除 dashscope 佔位金鑰與錄音檔名
- [x] `docs/`、`.scratch/` 改為進版控；已追蹤的 `.DS_Store` 移出 index
