# 第三方軟體與來源

MeetingSTT 的 MIT 授權只適用於自有程式碼。各元件的著作權、授權條款與免責聲明分別保留。桌面版請開啟「工作台 → 關於與開源授權」，或在安裝目錄的 web_dist/licenses 閱讀原文。macOS 位於 MeetingSTT.app/Contents/Resources。

## 獨立執行工具

- FFmpeg 與 FFprobe 由 FFmpeg 開發者提供。官方 CI 使用 FFmpeg 9.1 原始碼，未修改上游程式碼，停用自動載入外部函式庫、GPL 與非自由選項，採 LGPL 2.1 或後續版本。安裝時如有調整連結路徑，見對應版本的建置腳本。其他自行指定的二進位檔請核對實際的 -L 和 -buildconf。
- Pandoc 3.9 © John MacFarlane 與貢獻者，主要採 GPL 2.0 或後續版本，例外另見 Pandoc-COPYRIGHT。供 Word 匯出使用的 pypandoc 1.17 包裝程式採 MIT。
- uv 0.5.14 © Astral Software Inc.，依 MIT 條款使用。獨立 CPython 3.12.8 及內含元件的聲明見隨附 Python LICENSE.txt。Windows 安裝程式以 Inno Setup 製作，感謝 Jordan Russell 與 Martijn Laan。

## 桌面與網頁

- 系統匣使用 pystray © 2016–2022 Moses Palmér，適用 LGPL 3.0 或後續版本。使用者可以修改、替換相容版本及為這些變更進行除錯與逆向工程。原始 Python 檔案與 COPYING、COPYING.LGPL 隨套件保留。可將相容版本安裝於自己的 Python 環境並由原始碼啟動 meeting-desktop，修改已簽署的應用程式可能需重新簽署。
- certifi 包含 MPL 2.0 涵蓋的 Mozilla 憑證資料。OpenCC-Python 包含 OpenCC 的詞典與設定，保留其 NOTICE。其他 Python 發行套件依各平台實際安裝清單列出。
- 前端含 React、TanStack Query、Lucide 與 Feather 圖示、diff、Tailwind CSS 等。字型 Inter、JetBrains Mono、Noto Sans TC 適用 SIL OFL 1.1。網頁建置時自動彙整版權及授權原文。

## 如何取得對應原始碼

請至 https://github.com/takahope/meeting_stt/releases 選取與應用程式版本相同的發布項目，免費下載檔名結尾為 ThirdParty-Sources.zip 的附件。內含 FFmpeg、Pandoc、pystray、certifi 等來源與建置資料，檔案雜湊見 SHA256SUMS.txt。Licenses.zip 分別列出兩平台資料。自行建置者請依 docs/notes/desktop-installer-guide.md 保留及散布實際對應的原始碼。

若找不到對應材料，請在 https://github.com/takahope/meeting_stt/issues 提供版本與作業系統，請勿提供會議資料。
