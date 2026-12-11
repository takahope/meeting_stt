ticket 02–09 在 WSL 上都做完了：整套測試 50 passed、1 skipped（Mac 冒煙測試），共 11 個 commit。需要在 Mac 上做的 01 和 10

  還沒做。

  進度

  ┌────────────────────────┬────────────────────────────────────────────────────────┐

  │         Ticket         │                          狀態                          │

  ├────────────────────────┼────────────────────────────────────────────────────────┤

  │ 02、03、05、06、07、09 │ 完成                                                   │

  ├────────────────────────┼────────────────────────────────────────────────────────┤

  │ 04 繁體與幻覺過濾      │ 程式與測試完成，但 mlx-whisper 參數名稱要在 Mac 上核對 │

  ├────────────────────────┼────────────────────────────────────────────────────────┤

  │ 08 會議總結            │ 完成，已用真的 agy 跑過                                │

  ├────────────────────────┼────────────────────────────────────────────────────────┤

  │ 01 環境實測            │ agy 部分已完成，mlx-whisper 與 pyannote 要在 Mac 上做  │

  ├────────────────────────┼────────────────────────────────────────────────────────┤

  │ 10 冒煙測試與驗收      │ 要在 Mac 上做                                          │

  └────────────────────────┴────────────────────────────────────────────────────────┘

  實作時發現並修掉的三個問題

  1. 錄音不存在時：原本噴出原始 traceback、結束碼是 1，現在改成訊息加結束碼 2，而且不會建立輸出資料夾。

  2. 重跑指令不能直接貼上執行：原本用 python3 加相對路徑，在虛擬環境外會因為缺 opencc

     失敗。現在用虛擬環境的直譯器和絕對路徑，也已實際貼上執行過。

  3. 逐字稿不能經 stdin 交給 agy：這是你在 Q6 決定的做法。這台 WSL 裝了 agy 1.4.2，實測它不會把 stdin 當作提示詞內容。agent

     會想用工具去讀 stdin，被 headless 模式拒絕，最後回傳結束碼 0、輸出為空。--mode plan

     也沒用，它會產出「實作計畫」檔而不是摘要。

  重新決策的結果

  按 spec 3.7 的規定，我停下來問你，你選了「放進 argv」。現在逐字稿放在提示詞裡，stdin 設為 DEVNULL，不再用 --mode

  plan，提示詞超過 100,000 bytes（約 2 小時會議）就不呼叫 agy 並明確報錯。我用真的 agy

  和假的逐字稿跑過一次，結果是完整的三個章節，待辦表格的時間戳記也對得上。實測記錄在

  docs/notes/[2026-10-19-agy-findings.md](http://2026-10-19-agy-findings.md)，spec、plan 和 ticket 都已同步。

  還沒驗證的部分

  - FFmpeg 沒有裝（這台機器找不到），所以 [audio.py](http://audio.py) 只用 mock 測過，沒用真的 FFmpeg 跑過。

  - mlx-whisper 和 pyannote 完全沒跑過，測試都是 mock，要等 ticket 01 和 10 在 Mac 上確認。

  - 長會議的逾時：這次三小段的逐字稿就花了約 58 秒，--print-timeout 5m 夠不夠長會議要等 ticket 10 用真實長度確認。

  - 總結裡「SPEAKER\_00 (王經理)」是模型的推論，不一定對，驗收時要看。

  其他注意事項

  - spec 和測試原本範例用的 --agy-model "Gemini 3.7 Pro" 在這個 agy 上不被辨識。可用的名稱要用 agy models 查，例如 Gemini 3.8

    Flash (High)；不帶 --agy-model 則用預設模型。

  - 實驗送了幾次簡短的假資料到雲端模型，內容不是會議資料。實驗 D 還在 \~/.gemini/antigravity-cli/brain/ 留下一個無害的

    implementation\_[plan.md](http://plan.md)，可以直接刪。

  - tests/test\_smoke\_[mac.py](http://mac.py) 還沒 commit，它屬於 ticket 10。

  你在 Mac 上要做的事

  1. 做完 ticket 01 剩下的三項：安裝依賴、核對 mlx-whisper 參數與 ModelHolder 屬性名稱、確認 pyannote 在 MPS 上能載入（先到

     Hugging Face 同意兩個 gated 模型的條款）。

  2. 做 ticket 10：先用一段 30 秒的錄音跑冒煙測試，再用自錄的模擬會議做驗收。

  如果 ticket 01 發現 mlx-whisper 參數名稱有出入，改的是 pipeline/[asr.py](http://asr.py) 的兩個函式，其他程式碼不受影響。
---

## 2026-12-10：多引擎與自我演化詞庫（multi-asr-glossary）

規格：`docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md`（定案）；ADR 0002。Ticket 在 `.scratch/multi-asr-glossary/issues/`。

| Ticket | 狀態 | 依賴 |
|---|---|---|
| 00 保護公開 repo | done | — |
| 01 M0 Mac 實測 | done | — |
| 02 Engine 介面、Segment、raw_asr.json | done | 01 |
| 03 計時投影 | done | 02 |
| 04 import-raw 端到端 | done | 03 |
| 05 Colab 薄化 | done | 04 |
| 06 LLM Provider 與隱私開關 | done | — |
| 07 Prompt 集中 | done | 06 |
| 08 詞庫 repository 與種子 | done | — |
| 09 拼音檢索 | done | 08 |
| 10 事前提示詞與 export-prompts | done | 09 |
| 11 批次融合校正 | done | 06、07、09 |
| 12 軌道 A 回寫 | done | 11、08 |
| 13 引擎報告、docx、融合接線 | done | 11、12、16 |
| 14 learn 軌道 B | done | 12 |
| 15 HTTP 審閱 API | done | 14 |
| 16 Mac MLX Engine | done | 01、05 |
| 17 正確稿量測 meeting eval | done | — |
| 18 learn --reference | done | 17、19 |
| 19 verify-alias／promote | done | — |
| 20 引擎輸出讀入轉繁（s2tw） | done | 17、18 |
| 21 正確稿學習只學既有詞條的誤聽 | done | 18 |
| 22 待審別名審查檔附上下文 | done | 18、21 |
| 23 本機 LLM 預設關閉思考模式 | done | 11 |
| 24 unverify-alias 取消別名驗證 | done | 19 |
| 25 審閱 API 取消驗證端點 | done | 24 |
| 26 校正／總結思考開關分開 | done | 23 |

00–16 已合併至 master（2026-12-10）。17–24 完成，feat/reference-eval-learn 已併入 feat/review-api-v2（2026-12-11，尚未併入 master）；下一步：使用者提供第一份正確逐字稿後跑 meeting eval，再討論方案 2 的調整與 replace.py 邊界檢查。
