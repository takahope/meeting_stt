# 16: M6：Mac MLX Engine 實作與冒煙測試

**What to build:** 依 M0 實測結果實作 cohere、breeze、qwen3 的 MLX Engine 與 Nemotron-3（或 M0 決定的後端）Mac 實作；`meeting transcribe` 在 Mac 本機完成全流程；更新 `pyproject.toml` extras 與 README。

**Blocked by:** 01、05

**Status:** done（2026-12-10）

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §5.2、§5.3；用語依 `GLOSSARY.md`。

- [x] Mac 冒煙測試（`pytest -m mac`）跑完三 Engine + 說話者辨識 + import 後段
- [x] 依 M0 結論移除或保留 pyannote 3.x 版本上限，並記錄理由（全部移除，升至 pyannote>=4.2.0）
- [x] `meeting_pipeline.py` 改用 `pipeline.cli.add_llm_args`／`resolve_llm_args`，移除重複的 LLM／隱私參數解析
- [x] 說話者辨識後端名稱依平台自動解析：`nemotron3` 在 darwin arm64 路由至 MPS 實作，在 CUDA 環境路由至 `nemotron3-cuda`
