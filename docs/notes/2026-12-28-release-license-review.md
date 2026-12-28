# MeetingSTT 桌面版發布前授權評估

評估日期為 2026-12-28，程式版本為 `79b7aeb`。本文件是發行準備清單，尚不能作為正式的第三方授權聲明或法律意見。

**建議先保留 GitHub Draft。** 對外散布前應先解決隨附 GPL 可執行檔的對應原始碼供應、第三方授權原文缺漏，以及自有程式的使用授權。即使免費提供下載，也要檢查這些條件。

## 核對範圍

- 本機完整 macOS 測試包 `MeetingSTT-0.0.0-ci-check-arm64.dmg` 的同次建置 App 含 Python 3.12.8、uv 0.5.14、FFmpeg、FFprobe、19 個外部動態函式庫及下表列出的 Python 發行套件。前端另以安全修補後正式建置 `index-p5dzoQyf.js` 盤點。兩者來自不同建置，勿把這些版本直接當成 GitHub 成品清單。
- Windows 依 `packaging/windows/build_installer.ps1`、`MeetingSTT.iss` 及工作流程判讀，尚未解開實際 Windows 安裝檔。macOS 依 `packaging/macos/build_dmg.sh` 及上述本機成品判讀。未驗收 GitHub 草稿內的最終檔案。
- 工作流程只上傳安裝檔與校驗碼，未見專門產生涵蓋下列組件的授權文件或原始碼附件。版本未完全鎖定，尤其是 macOS runner 的 FFmpeg 與兩平台安裝的 Python 相依套件。

## 發布前優先事項

| 項目 | 實際證據 | 要完成的工作 |
|---|---|---|
| FFmpeg、FFprobe 及編解碼器 | macOS 本機 FFmpeg 9.0.2 的 `-L` 顯示 GPL-3.0-or-later，啟用 GPL、version3、x264、x265。打包腳本重寫動態連結路徑。Windows 取 Gyan 7.1 essentials，只複製兩個 exe | 保存兩平台實際版本、來源、`-L`、`-buildconf`、建置配方、相依原始碼及變更說明，附適用授權和免責聲明。依實際編譯選項核對各編碼器、函式庫的授權及相容性，不能只註明 LGPL。見 [FFmpeg](https://ffmpeg.org/legal.html)、[Gyan](https://www.gyan.dev/ffmpeg/builds/)、[GPLv3 第 5、6 條](https://spdx.org/licenses/GPL-3.0-only.html) |
| Pandoc | `pypandoc_binary` 1.17 的 Python 包裝程式標為 MIT，但 `pypandoc/files/pandoc` 實為 3.9，供 DOCX 匯出 | 補包裝程式 MIT 原文與 Pandoc 授權、版權、例外及內含元件聲明。按實際二進位版本準備對應原始碼及建置腳本。見 [Pandoc COPYRIGHT](https://github.com/jgm/pandoc/blob/main/COPYRIGHT)、[GPLv2 第 3 條](https://spdx.org/licenses/GPL-2.0-only.html) |
| 系統匣 pystray | 啟動器直接匯入，0.19.5 原始碼標為 LGPL-3.0-or-later，套件保留 COPYING 與 COPYING.LGPL | 在產品聲明中顯著標明使用此函式庫，保留兩份授權、來源及對應程式碼。驗證可替換相容修改版，避免最終使用條款妨礙修改及為除錯而逆向工程。見 [LGPLv3 第 4 條](https://spdx.org/licenses/LGPL-3.0-only.html) |
| 網頁程式與圖示 | 78 個 npm 套件有程式碼進入 JS，未見獨立授權彙整檔 | 附每個套件實際版權、條款及免責聲明。特別保留 [Lucide 與 Feather](https://lucide.dev/license) 的雙重來源、[MIT](https://opensource.org/license/mit)、[ISC](https://opensource.org/license/isc) 及 [diff 的 BSD 三條款](https://opensource.org/license/bsd-3-clause)。另核對 Tailwind CSS、forms、產生的樣式與內嵌圖示 |
| 字型 | Inter、JetBrains Mono、Noto Sans TC 均隨 web/dist 發送，三個 @fontsource 套件都有 LICENSE | 從各套件複製其版權及 [SIL OFL 1.1](https://openfontlicense.org/open-font-license-official-text/) 全文，核對 Noto 字型內嵌版權與原始上游資訊。可讀的隨附文字檔最便於驗收 |
| Python、uv 與其他套件 | Python 標準庫含 LICENSE.txt，OpenCC 含 NOTICE.txt，pyobjc-core 與 pypandoc_binary 的安裝清單未找到獨立授權檔。腳本只取 uv 執行檔 | 保存 [Python 授權](https://docs.python.org/3.12/license.html) 及 standalone 所含元件授權，按 [uv](https://github.com/astral-sh/uv) 確切版本選用適用授權並核對 Rust 相依項。補漏掉的上游聲明，保留 [Apache-2.0 第 4 條](https://www.apache.org/licenses/LICENSE-2.0) 適用的 NOTICE。對 certifi 的 [MPL-2.0](https://www.mozilla.org/en-US/MPL/2.0/) 涵蓋檔案確認來源與取得方式。另查 pip 內嵌套件、Pillow 等 wheel 內的原生函式庫 |
| 自有程式 | 根目錄未見 LICENSE，Windows AppPublisher 為 MeetingSTT | 確認實際著作財產權人、外部貢獻與使用範圍，再決定專有使用條款或開源授權。第三方元件另依原條款。不可僅看發行者欄位推定權利歸屬。見 [未指定授權的效果](https://choosealicense.com/no-permission/) |

### 原始碼提供方式

較容易核查的做法是在同一個 Release 提供與二進位逐版對應的第三方原始碼包、建置及安裝腳本、補丁、版本清單和校驗值。使用其他來源伺服器時要逐一確認授權允許、連結明確、取得條件與可用期間符合規定。GitHub 自動生成的 MeetingSTT 原始碼壓縮檔只涵蓋這個倉庫，未涵蓋外部下載的工具。若無法取得完整對應原始碼，可評估改成由使用者自行安裝相應工具，再重新檢查安裝體驗與實際散布內容。

FFmpeg 由獨立程序處理音訊，Pandoc 由 pypandoc 呼叫。若工具與主程式是獨立作品的彙集，GPL 不會僅因共同打包就擴及整個主程式。若改採直接連結、嵌入或緊密結合，要重新評估。使用 GPL 元件本身的散布義務仍存在。

### 選用項目與建置工具

本機完整包未發現 GGUF、ONNX、safetensors 模型權重。Qwen4 是設定檔名稱，無法據此判定模型權利。模型、CUDA、PyTorch、本機推論引擎與首次下載的 jieba 詞典應按實際來源、下載方式和用途另列。若改成預載、鏡像或代發，應先核對再散布權利。模型的使用條件仍可能適用。例如 [pyannote Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) 標示 CC BY 4.0 且有存取條件，[Nemotron-3](https://huggingface.co/nvidia/Nemotron-3-Diarization) 標示 OpenMDW 1.1。使用者自選的 GGUF 必須查其實際模型卡及衍生來源。

僅測試時使用的 Vitest、jsdom、Playwright 不因出現在鎖定檔就必然是交付程式的一部分。Windows 安裝器需保留 Inno Setup 既有版權及網址，產品文件另致謝屬可選項，見 [Inno Setup License](https://jrsoftware.org/files/is/license.txt)。

## 雙平台驗收清單

- [ ] 以最終建置產生平台專屬清單，逐一核對版權人、版本、授權、來源網址、修改與校驗值。以實際安裝目錄為準。
- [ ] 把 THIRD_PARTY_NOTICES、完整授權原文、必要的 NOTICE 及原始碼取得說明放進兩個安裝包。建議在「關於」提供離線入口，另在 Release 附上相同資料。
- [ ] Windows 安裝後與 macOS 掛載後實際開啟文件，驗證原始碼取得與可替換性。缺漏先保留草稿，修正後重新建置並更新 SHA256SUMS。
- [ ] 留存授權審查紀錄。若計畫閉源商用，對 GPL 結合邊界、編解碼器專利與客戶合約另請法律專業人士確認。

## 附錄 A　前端產物盤點

以 Vite 重新建置並檢查 Rollup 輸出中有實際渲染程式碼的模組，回溯最近一層具有名稱及版本的 npm 套件。表中的檔案在開發依賴目錄內找到，仍需確保交付版包含相關原文。此方法未涵蓋所有 CSS、字型、由建置工具注入的程式或套件內自帶的其他程式。

| 套件 | 版本 | 套件宣告 | 原文檔 |
|---|---|---|---|
| @tanstack/query-core | 5.108.7 | MIT | LICENSE |
| @tanstack/react-query | 5.108.7 | MIT | LICENSE |
| @ungap/structured-clone | 1.4.0 | ISC | LICENSE |
| bail | 2.0.2 | MIT | license |
| ccount | 2.0.1 | MIT | license |
| comma-separated-tokens | 2.0.3 | MIT | license |
| decode-named-character-reference | 1.3.0 | MIT | license |
| devlop | 1.1.0 | MIT | license |
| diff | 8.0.4 | BSD-3-Clause | LICENSE |
| escape-string-regexp | 5.0.0 | MIT | license |
| estree-util-is-identifier-name | 3.0.0 | MIT | license |
| extend | 3.0.2 | MIT | LICENSE |
| hast-util-to-jsx-runtime | 2.3.7 | MIT | license |
| hast-util-whitespace | 3.0.0 | MIT | license |
| html-url-attributes | 3.0.1 | MIT | license |
| inline-style-parser | 0.2.9 | MIT | LICENSE |
| is-plain-obj | 4.1.0 | MIT | license |
| longest-streak | 3.1.0 | MIT | license |
| lucide-react | 0.468.0 | ISC | LICENSE |
| markdown-table | 3.1.0 | MIT | license |
| mdast-util-find-and-replace | 3.0.5 | MIT | license |
| mdast-util-from-markdown | 2.1.0 | MIT | license |
| mdast-util-gfm | 3.1.0 | MIT | license |
| mdast-util-gfm-autolink-literal | 2.1.2 | MIT | license |
| mdast-util-gfm-footnote | 2.1.0 | MIT | license |
| mdast-util-gfm-strikethrough | 2.0.1 | MIT | license |
| mdast-util-gfm-table | 2.0.1 | MIT | license |
| mdast-util-gfm-task-list-item | 2.0.1 | MIT | license |
| mdast-util-phrasing | 4.1.0 | MIT | license |
| mdast-util-to-hast | 13.2.2 | MIT | license |
| mdast-util-to-markdown | 2.2.6 | MIT | license |
| mdast-util-to-string | 4.0.0 | MIT | license |
| micromark | 4.0.3 | MIT | license |
| micromark-core-commonmark | 2.0.4 | MIT | license |
| micromark-extension-gfm | 3.0.0 | MIT | license |
| micromark-extension-gfm-autolink-literal | 2.1.0 | MIT | license |
| micromark-extension-gfm-footnote | 2.1.0 | MIT | license |
| micromark-extension-gfm-strikethrough | 2.1.0 | MIT | license |
| micromark-extension-gfm-table | 2.1.2 | MIT | license |
| micromark-extension-gfm-task-list-item | 2.1.0 | MIT | license |
| micromark-factory-destination | 2.0.1 | MIT | license |
| micromark-factory-label | 2.0.1 | MIT | license |
| micromark-factory-space | 2.1.0 | MIT | license |
| micromark-factory-title | 2.0.1 | MIT | license |
| micromark-factory-whitespace | 2.0.1 | MIT | license |
| micromark-util-character | 2.1.1 | MIT | license |
| micromark-util-chunked | 2.0.1 | MIT | license |
| micromark-util-classify-character | 2.0.1 | MIT | license |
| micromark-util-combine-extensions | 2.0.1 | MIT | license |
| micromark-util-decode-numeric-character-reference | 2.0.2 | MIT | license |
| micromark-util-decode-string | 2.0.1 | MIT | license |
| micromark-util-edit-map | 1.0.0 | MIT | license |
| micromark-util-html-tag-name | 2.0.1 | MIT | license |
| micromark-util-normalize-identifier | 2.0.1 | MIT | license |
| micromark-util-resolve-all | 2.0.1 | MIT | license |
| micromark-util-sanitize-uri | 2.0.1 | MIT | license |
| micromark-util-subtokenize | 2.1.0 | MIT | license |
| property-information | 7.2.0 | MIT | license |
| react | 19.3.1 | MIT | LICENSE |
| react-dom | 19.3.1 | MIT | LICENSE |
| react-markdown | 9.1.0 | MIT | license |
| react-router | 7.18.7 | MIT | LICENSE.md |
| remark-gfm | 4.0.1 | MIT | license |
| remark-parse | 11.0.0 | MIT | license |
| remark-rehype | 11.1.2 | MIT | license |
| scheduler | 0.28.0 | MIT | LICENSE |
| space-separated-tokens | 2.0.2 | MIT | license |
| style-to-object | 2.0.2 | MIT | LICENSE |
| trim-lines | 3.0.1 | MIT | license |
| trough | 2.2.0 | MIT | license |
| unified | 11.0.5 | MIT | license |
| unist-util-is | 6.0.1 | MIT | license |
| unist-util-position | 5.0.0 | MIT | license |
| unist-util-stringify-position | 4.0.0 | MIT | license |
| unist-util-visit | 5.2.0 | MIT | license |
| unist-util-visit-parents | 6.1.0 | MIT | license |
| vfile | 6.0.3 | MIT | license |
| vfile-message | 4.0.4 | MIT | license |

### 另查的字型與樣式套件

| 套件 | 版本 | 套件宣告 |
|---|---|---|
| @fontsource/inter | 5.3.1 | OFL-1.1 |
| @fontsource/jetbrains-mono | 5.3.1 | OFL-1.1 |
| @fontsource/noto-sans-tc | 5.3.2 | OFL-1.1 |
| tailwindcss | 3.4.19 | MIT |
| @tailwindcss/forms | 0.5.11 | MIT |

## 附錄 B　本機完整版 macOS 的 Python 發行套件

排除 MeetingSTT 本身。依套件中繼資料及安裝檔清單掃描，末欄只表示路徑含 LICENSE、NOTICE 或 COPYING，不能證明內容完整，也未排除其他檔名或內嵌的授權。

| 套件 | 版本 | 宣告或分類 | 找到候選檔 |
|---|---|---|---|
| annotated-doc | 0.0.7 | MIT | 有 |
| annotated-types | 0.9.0 | MIT | 有 |
| anyio | 4.16.0 | MIT | 有 |
| certifi | 2026.11.20 | MPL-2.0 | 有 |
| cffi | 2.1.1 | MIT-0 | 有 |
| charset-normalizer | 3.5.3 | MIT | 有 |
| click | 8.5.1 | BSD-3-Clause | 有 |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | 有 |
| distro | 1.9.0 | Apache License, Version 2.0 | 有 |
| fastapi | 0.169.1 | MIT | 有 |
| google-auth | 2.63.7 | Apache 2.0 | 有 |
| google-genai | 3.12.0 | Apache-2.0 | 有 |
| h11 | 0.16.0 | MIT | 有 |
| httpcore | 1.0.9 | BSD-3-Clause | 有 |
| httpcore2 | 2.18.2 | BSD-3-Clause | 有 |
| httpx | 0.29.0 | BSD-3-Clause | 有 |
| httpx2 | 2.18.2 | BSD-3-Clause | 有 |
| idna | 3.22 | BSD-3-Clause | 有 |
| opencc-python-reimplemented | 0.1.7 | Apache License | 有 |
| opentelemetry-api | 1.46.2 | Apache-2.0 | 有 |
| pillow | 13.0.0 | MIT-CMU | 有 |
| pip | 24.3.1 | MIT | 有 |
| psutil | 7.2.2 | BSD-3-Clause | 有 |
| pyasn1 | 0.6.5 | BSD-2-Clause | 有 |
| pyasn1_modules | 0.4.2 | BSD | 有 |
| pycparser | 3.12 | BSD-3-Clause | 有 |
| pydantic | 2.14.4 | MIT | 有 |
| pydantic_core | 2.50.5 | MIT | 有 |
| pyobjc-core | 13.1 | MIT | 待補查 |
| pyobjc-framework-Cocoa | 13.1 | MIT | 有 |
| pyobjc-framework-Quartz | 13.1 | MIT | 有 |
| pypandoc_binary | 1.17 | MIT | 待補查 |
| pypinyin | 0.56.0 | MIT | 有 |
| pystray | 0.19.5 | LGPLv3 | 有 |
| python-multipart | 0.0.37 | Apache-2.0 | 有 |
| requests | 2.34.2 | Apache-2.0 | 有 |
| six | 1.17.0 | MIT | 有 |
| sniffio | 1.3.1 | MIT OR Apache-2.0 | 有 |
| starlette | 1.11.2 | BSD-3-Clause | 有 |
| tenacity | 9.1.4 | Apache 2.0 | 有 |
| truststore | 0.10.5 | MIT | 有 |
| typing-inspection | 0.4.5 | MIT | 有 |
| typing_extensions | 4.16.0 | PSF-2.0 | 有 |
| urllib3 | 2.8.1 | MIT | 有 |
| uvicorn | 0.58.0 | BSD-3-Clause | 有 |
| websockets | 17.4 | BSD-3-Clause | 有 |

## 附錄 C　本機完整版 macOS 隨 FFmpeg 工具組攜帶的動態函式庫

下列是 Resources/lib 的檔名，檔名中的 ABI 版本不能取代套件完整版本。另須核對靜態連結部分。

- `libSvtAv1Enc.4.dylib`
- `libavcodec.63.dylib`
- `libavdevice.63.dylib`
- `libavfilter.12.dylib`
- `libavformat.63.dylib`
- `libavutil.61.dylib`
- `libcrypto.4.dylib`
- `libdav1d.7.dylib`
- `liblzma.5.dylib`
- `libmp3lame.0.dylib`
- `libmpg123.0.dylib`
- `libopus.0.dylib`
- `libssl.4.dylib`
- `libswresample.7.dylib`
- `libswscale.10.dylib`
- `libvmaf.3.dylib`
- `libvpx.12.dylib`
- `libx264.165.dylib`
- `libx265.217.dylib`
