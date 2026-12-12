# Design System: Meeting STT Review（定案：變體 B）

會議轉錄審閱工具：單人、本機、桌面版（≥1280px）。介面文字一律繁體中文（台灣用語）。所有範例資料都是虛構的。

## 1. Visual Theme & Atmosphere

高資訊密度的開發者工具風（GitHub 暗色系）：安靜、精確、少裝飾，讓逐字稿文字成為主角。**預設暗色**（為長時間校稿而設計），另有對應的亮色主題（跟隨系統）。不使用插畫、大面積漸層或玻璃擬態。

## 2. Color Palette & Roles

Tailwind tokens 定義在 `design-systems/final/tailwind.config.js`，以下為暗色值，亮色對應值放在括號內。

### Foundation
- **canvas** `#0d1117`（`#ffffff`）：頁面底色
- **surface** `#161b22`（`#f6f8fa`）：側欄、面板
- **surface-elevated** `#21262d`（`#ffffff` 加陰影）：popover、對話框
- **surface-hover** `#1f242c`（`#eaeef2`）
- **border** `#30363d`（`#d0d7de`）：`1px` hairline

### Accent
- **primary** `#0969da`，hover 時 `#1f6feb`：只用於主要動作按鈕與焦點框
- **primary-soft** `#12263f`（`#ddf4ff`）加 **primary-accent** `#58a6ff`（`#0969da`）：目前所在的導覽項目、選取列

### Text
- **text-main** `#e6edf3`（`#1f2328`）
- **text-muted** `#8d96a0`（`#656d76`）：時間碼、metadata

### Functional States
- **校正標記**：amber-bg `#3b2e00`（`#fff8c5`）、amber-line `#d4a72c`（底線）、amber-text `#f2cc60`（`#7d4e00`）
- **success** `#3fb950`、success-soft `#12261e`：已驗證、核准、本機徽章
- **danger** `#f85149`、danger-soft `#331718`：駁回、撤銷、失敗
- **cloud（雲端徽章）** `#db6d28`、cloud-soft `#341a0b`（亮色 `#bc4c00` 加 `#fff1e5`）
- **diff**：新增 `#12261e`／`#7ee787`；刪除 `#331718`／`#ffa198`
- **任務狀態徽章**：queued 灰、running 藍（脈動點）、llm_done 綠、human_reviewed 紫 `#a371f7`、failed 紅

## 3. Typography Rules

- **介面**：`Inter` 搭配 `"Noto Sans TC"`；標題同一組字體，字重 600。（不使用 Archivo 和 Lato，兩者都沒有中文字形。）
- **逐字稿、引擎原文、時間碼**：`"JetBrains Mono"` 搭配 `"Noto Sans Mono CJK TC"`、`"Noto Sans TC"`。
- 字級：ui-xs `11/16`、ui-sm `12/18`、ui-base `13/20`（基準）、ui-md `14/22`、ui-title `16/24` 600、頁面標題 `20/28` 600；mono-sm `12.5/21`、mono-base `14/24`。
- 數字一律 tabular-nums。

## 4. Component Stylings

- **Buttons**：高 `28px`（緊湊）或 `32px`，圓角 `6px`。主要按鈕為 primary 實心；次要按鈕為 border 描邊；危險操作為 danger 描邊，確認步驟才轉為實心。
- **Tables／Lists**：列高 `32–36px`，滑過時使用 surface-hover，選取時使用 primary-soft 加左側 `2px` primary-accent。
- **Badges**：圓角 `4px`，ui-xs，色點加文字。
- **Inputs**：高 `28–32px`，背景 canvas，border 描邊，焦點時 primary `2px` ring。
- **Popover**：surface-elevated，`6px` 圓角，用來顯示「原文 → 校正、來源、信心」。
- **kbd**：`J` `K` `⌘↵` `?` 的小方塊，border 描邊、ui-xs、mono 字體。
- **Icons**：Material Symbols Outlined，`18px`。

## 5. Layout Principles

- 左側導覽列可收合：展開 `220px`，收合 `52px`（只顯示圖示），項目依序為儀表板、任務、詞庫、維護、LLM 設定。
- 內容區不設最大寬度；間距以 `4px` 為基準，面板內距 `12–16px`。
- 逐段審閱頁採三欄：段落清單 `260px`、定稿編輯區（彈性寬度）、各引擎對照 `~40%`。

## 6. Design System Notes for Stitch Generation

- **Atmosphere keywords**：dense developer tool, GitHub dark, calm neutral grays, single blue accent #0969da, monospace transcript text, dark default with light counterpart.
- **一致性**：每個畫面都共用同一個導覽列與 `design-systems/final/tailwind.config.js`。
- **資料**：只使用虛構的資安週會內容（例如零信任架構、EDR、SOC 告警分流、MFA、弱點掃描），說話者為「主持人」「資安組 林工程師」「網管 陳組長」。
