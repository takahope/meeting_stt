#!/usr/bin/env bash
set -euo pipefail

# 會議語音轉錄工作台（MeetingSTT）macOS .app 與 .dmg 打包腳本
# 採用三層分離架構：
#   1. 主程式套件：MeetingSTT.app/Contents/Resources/app（唯讀／可覆蓋升級）
#   2. 運行期虛擬環境：~/Library/Application Support/MeetingSTT/runtime（跨小版升級保留）
#   3. 使用者資料：~/.config/meeting-stt 與 ~/.local/share/meeting-stt（永不自動刪除）

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

VERSION="0.1.0"
OUT_DIR="$REPO_ROOT/build/macos"
WORK_DIR=""
SMOKE_MODE=0
SKIP_WEB_BUILD=0
KEEP_APP=0

# 預設釘選之 Apple Silicon (arm64) 工具鏈版本（可透過 CLI 參數覆寫）
DEFAULT_PYTHON_STANDALONE_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20240713/cpython-3.12.4%2B20240713-aarch64-apple-darwin-install_only.tar.gz"
DEFAULT_UV_VERSION="0.13.5"

PYTHON_STANDALONE_URL="$DEFAULT_PYTHON_STANDALONE_URL"
UV_VERSION="$DEFAULT_UV_VERSION"
FFMPEG_BIN=""
FFPROBE_BIN=""
UV_BIN=""

APP_NAME="MeetingSTT"
APP_DISPLAY_NAME="會議語音轉錄工作台"
BUNDLE_ID="org.meeting-stt.desktop"
MIN_MACOS_VERSION="13.0"
CLEANUP_WORK_DIR=0

log_info() {
  printf '[INFO] %s\n' "$*"
}

log_warn() {
  printf '[WARN] %s\n' "$*" >&2
}

log_error() {
  printf '[ERROR] %s\n' "$*" >&2
}

die() {
  log_error "$*"
  exit 1
}

usage() {
  cat <<'EOF'
用法：packaging/macos/build_dmg.sh [選項]

選項：
  --version <VER>                應用程式版本號（預設：0.1.0）
  --out-dir <DIR>                產物輸出目錄（預設：<repo>/build/macos）
  --work-dir <DIR>               暫存組裝目錄（預設使用 mktemp -d 並於結束時自動清理）
  --smoke                        快速本機煙霧驗證模式：略過下載大型外部二進位檔，
                                 仍產出完整 .app、Info.plist、入口腳本、web_dist 與真實 .dmg
  --skip-web-build               跳過前端 npm run build（重用既有 web/dist；
                                 搭配 --smoke 且 web/dist 不存在時建立最小有效 index.html）
  --keep-app                     除了 .dmg 外，同步保留 MeetingSTT.app 至輸出目錄以便檢驗
  --python-standalone-url <URL>  指定 python-build-standalone（aarch64-apple-darwin）下載網址
  --uv-version <VER>             指定下載之 uv 版本號（預設：0.13.5）
  --ffmpeg-bin <PATH>            指定要隨附的 ffmpeg 執行檔路徑
  --ffprobe-bin <PATH>           指定要隨附的 ffprobe 執行檔路徑
  --uv-bin <PATH>                指定要隨附的 uv 執行檔路徑
  -h, --help                     顯示本說明訊息
EOF
}

require_value() {
  local flag="$1"
  local remaining="$2"
  if [[ "$remaining" -lt 2 ]]; then
    die "參數 $flag 需要指定值；請執行 --help 查看說明。"
  fi
}

xml_escape() {
  local value="$1"
  value="${value//&/&amp;}"
  value="${value//</&lt;}"
  value="${value//>/&gt;}"
  value="${value//\"/&quot;}"
  value="${value//\'/&apos;}"
  printf '%s' "$value"
}

validate_version() {
  local ver="$1"
  if [[ -z "$ver" ]]; then
    die "版本號不可為空白。"
  fi
  case "$ver" in
    */*|*\\*|*[[:space:]]*)
      die "版本號不可包含斜線或空白字元：$ver"
      ;;
  esac
}

copy_tree() {
  local src="$1"
  local dst="$2"
  if command -v ditto >/dev/null 2>&1; then
    ditto "$src" "$dst"
  else
    cp -R "$src" "$dst"
  fi
}

install_executable() {
  local src="$1"
  local dst="$2"
  cp -f "$src" "$dst"
  chmod 755 "$dst"
}

download_file() {
  local url="$1"
  local dst="$2"
  command -v curl >/dev/null 2>&1 || die "找不到 curl，無法下載外部相依工具。"
  log_info "正在下載：$url"
  curl -fSL --retry 3 --retry-delay 2 -o "$dst" "$url"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      require_value "$1" "$#"
      VERSION="$2"
      shift 2
      ;;
    --out-dir)
      require_value "$1" "$#"
      OUT_DIR="$2"
      shift 2
      ;;
    --work-dir)
      require_value "$1" "$#"
      WORK_DIR="$2"
      shift 2
      ;;
    --smoke)
      SMOKE_MODE=1
      shift
      ;;
    --skip-web-build)
      SKIP_WEB_BUILD=1
      shift
      ;;
    --keep-app)
      KEEP_APP=1
      shift
      ;;
    --python-standalone-url)
      require_value "$1" "$#"
      PYTHON_STANDALONE_URL="$2"
      shift 2
      ;;
    --uv-version)
      require_value "$1" "$#"
      UV_VERSION="$2"
      shift 2
      ;;
    --ffmpeg-bin)
      require_value "$1" "$#"
      FFMPEG_BIN="$2"
      shift 2
      ;;
    --ffprobe-bin)
      require_value "$1" "$#"
      FFPROBE_BIN="$2"
      shift 2
      ;;
    --uv-bin)
      require_value "$1" "$#"
      UV_BIN="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "不支援的參數：$1（請執行 --help 查看說明）"
      ;;
  esac
done

validate_version "$VERSION"

if [[ "$(uname -s)" != "Darwin" ]]; then
  die "本打包腳本僅支援於 macOS 執行（目前系統：$(uname -s)）。"
fi

command -v hdiutil >/dev/null 2>&1 || die "找不到 hdiutil，無法封裝 .dmg 映像檔。"
command -v rsync >/dev/null 2>&1 || die "找不到 rsync，無法複製應用程式資源。"

mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"

if [[ -z "$WORK_DIR" ]]; then
  WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/meeting-stt-macos-build.XXXXXX")"
  CLEANUP_WORK_DIR=1
else
  mkdir -p "$WORK_DIR"
  WORK_DIR="$(cd "$WORK_DIR" && pwd)"
fi

cleanup() {
  if [[ "$CLEANUP_WORK_DIR" -eq 1 && -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
    rm -rf "$WORK_DIR"
  fi
}
trap cleanup EXIT

APP_BUNDLE="$WORK_DIR/${APP_NAME}.app"
CONTENTS_DIR="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_DIR="$CONTENTS_DIR/Resources"
APP_RES_DIR="$RESOURCES_DIR/app"
WEB_DIST_RES_DIR="$RESOURCES_DIR/web_dist"
BIN_RES_DIR="$RESOURCES_DIR/bin"
PYTHON_RES_DIR="$RESOURCES_DIR/python"
DMG_ROOT="$WORK_DIR/dmg_root"
DMG_PATH="$OUT_DIR/${APP_NAME}-${VERSION}-arm64.dmg"

log_info "開始建置 ${APP_NAME} v${VERSION}（模式：$([[ "$SMOKE_MODE" -eq 1 ]] && printf '煙霧驗證 --smoke' || printf '完整發行')）"
log_info "輸出目錄：$OUT_DIR"

rm -rf "$APP_BUNDLE" "$DMG_ROOT"
mkdir -p "$MACOS_DIR" "$APP_RES_DIR" "$WEB_DIST_RES_DIR" "$BIN_RES_DIR" "$PYTHON_RES_DIR" "$DMG_ROOT"

# 1. 準備前端靜態資源（web_dist）
WEB_SRC_DIR="$REPO_ROOT/web"
WEB_DIST_SRC="$WEB_SRC_DIR/dist"

if [[ "$SKIP_WEB_BUILD" -eq 0 ]]; then
  command -v npm >/dev/null 2>&1 || die "找不到 npm，無法編譯前端靜態資源（或可改用 --skip-web-build）。"
  log_info "編譯前端靜態資源（npm run build）..."
  (cd "$WEB_SRC_DIR" && npm run build)
fi

if [[ -d "$WEB_DIST_SRC" && -f "$WEB_DIST_SRC/index.html" ]]; then
  log_info "複製既有前端靜態資源：$WEB_DIST_SRC"
  rsync -a --exclude '.DS_Store' "$WEB_DIST_SRC/" "$WEB_DIST_RES_DIR/"
elif [[ "$SMOKE_MODE" -eq 1 && "$SKIP_WEB_BUILD" -eq 1 ]]; then
  log_warn "找不到 web/dist，煙霧驗證模式將建立最小有效 web_dist/index.html。"
  cat > "$WEB_DIST_RES_DIR/index.html" <<EOF
<!doctype html>
<html lang="zh-Hant">
  <head>
    <meta charset="utf-8" />
    <title>${APP_DISPLAY_NAME}（煙霧驗證）</title>
  </head>
  <body>
    <main><h1>${APP_DISPLAY_NAME}</h1><p>版本：$(xml_escape "$VERSION")</p></main>
  </body>
</html>
EOF
else
  die "找不到預編譯前端資源 $WEB_DIST_SRC/index.html；請移除 --skip-web-build 或先執行 npm run build。"
fi

# 2. 複製主程式原始碼（排除快取、機密、版控與會議輸出物）
log_info "複製主程式原始碼至 Contents/Resources/app..."
rsync -a \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude '*.pyo' \
  --exclude '.DS_Store' \
  --exclude '.git/' \
  --exclude '.venv/' \
  --exclude '.pytest_cache/' \
  --exclude 'node_modules/' \
  --exclude '.scratch/' \
  --exclude 'out/' \
  --exclude 'output/' \
  --exclude 'secrets.toml' \
  --exclude '.env' \
  --exclude '.env.*' \
  --exclude '*.m4a' \
  --exclude '*.mp3' \
  --exclude '*.mp4' \
  --exclude '*.wav' \
  --exclude '*.tmp' \
  "$REPO_ROOT/pipeline" "$APP_RES_DIR/"

rsync -a \
  "$REPO_ROOT/meeting_pipeline.py" \
  "$REPO_ROOT/pyproject.toml" \
  "$APP_RES_DIR/"

printf '%s\n' "$VERSION" > "$RESOURCES_DIR/VERSION"

# 3. 準備隨附二進位工具（ffmpeg / ffprobe / uv）與獨立 Python 3.12
bundle_optional_binary() {
  local label="$1"
  local explicit_path="$2"
  local dest_name="$3"

  if [[ -n "$explicit_path" ]]; then
    [[ -x "$explicit_path" ]] || die "指定的 $label 執行檔不存在或無法執行：$explicit_path"
    log_info "隨附指定 $label：$explicit_path"
    install_executable "$explicit_path" "$BIN_RES_DIR/$dest_name"
    return 0
  fi

  if [[ "$SMOKE_MODE" -eq 1 ]]; then
    log_info "煙霧驗證模式：略過自動下載／複製 $label。"
    return 0
  fi

  local host_path=""
  host_path="$(command -v "$dest_name" 2>/dev/null || true)"
  if [[ -n "$host_path" ]]; then
    log_info "隨附系統 $label：$host_path"
    install_executable "$host_path" "$BIN_RES_DIR/$dest_name"
    return 0
  fi

  return 1
}

if [[ "$SMOKE_MODE" -eq 1 ]]; then
  # 煙霧驗證模式：僅在明確提供覆寫路徑時複製，不下載外部大型檔案
  if [[ -n "$UV_BIN" ]]; then
    bundle_optional_binary "uv" "$UV_BIN" "uv"
  else
    log_info "煙霧驗證模式：略過下載 uv。"
  fi
  if [[ -n "$FFMPEG_BIN" ]]; then
    bundle_optional_binary "ffmpeg" "$FFMPEG_BIN" "ffmpeg"
  else
    log_info "煙霧驗證模式：略過隨附 ffmpeg。"
  fi
  if [[ -n "$FFPROBE_BIN" ]]; then
    bundle_optional_binary "ffprobe" "$FFPROBE_BIN" "ffprobe"
  else
    log_info "煙霧驗證模式：略過隨附 ffprobe。"
  fi
  log_info "煙霧驗證模式：略過下載 python-build-standalone 與預安裝雲端依賴。"
else
  # uv
  if [[ -n "$UV_BIN" ]]; then
    bundle_optional_binary "uv" "$UV_BIN" "uv"
  else
    UV_ARCHIVE="$WORK_DIR/uv-aarch64-apple-darwin.tar.gz"
    UV_EXTRACT_DIR="$WORK_DIR/uv_extract"
    UV_URL="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-aarch64-apple-darwin.tar.gz"
    mkdir -p "$UV_EXTRACT_DIR"
    download_file "$UV_URL" "$UV_ARCHIVE"
    tar -xzf "$UV_ARCHIVE" -C "$UV_EXTRACT_DIR"
    EXTRACTED_UV="$(find "$UV_EXTRACT_DIR" -type f -name uv | head -n 1 || true)"
    [[ -n "$EXTRACTED_UV" ]] || die "解壓 uv 壓縮檔後找不到 uv 執行檔。"
    install_executable "$EXTRACTED_UV" "$BIN_RES_DIR/uv"
  fi

  # ffmpeg / ffprobe
  if ! bundle_optional_binary "ffmpeg" "$FFMPEG_BIN" "ffmpeg"; then
    die "找不到 ffmpeg。請透過 --ffmpeg-bin <PATH> 指定，或先執行：brew install ffmpeg"
  fi
  if ! bundle_optional_binary "ffprobe" "$FFPROBE_BIN" "ffprobe"; then
    die "找不到 ffprobe。請透過 --ffprobe-bin <PATH> 指定，或先執行：brew install ffmpeg"
  fi

  # python-build-standalone (aarch64-apple-darwin)
  PY_ARCHIVE="$WORK_DIR/python-standalone-aarch64-apple-darwin.tar.gz"
  PY_EXTRACT_DIR="$WORK_DIR/python_extract"
  mkdir -p "$PY_EXTRACT_DIR"
  download_file "$PYTHON_STANDALONE_URL" "$PY_ARCHIVE"
  tar -xzf "$PY_ARCHIVE" -C "$PY_EXTRACT_DIR"
  [[ -d "$PY_EXTRACT_DIR/python" ]] || die "解壓 python-build-standalone 後找不到 python/ 目錄。"
  rm -rf "$PYTHON_RES_DIR"
  mv "$PY_EXTRACT_DIR/python" "$PYTHON_RES_DIR"

  BUNDLED_PYTHON="$PYTHON_RES_DIR/bin/python3"
  [[ -x "$BUNDLED_PYTHON" ]] || die "隨附獨立 Python 執行檔不存在或不可執行：$BUNDLED_PYTHON"

  # 預先安裝核心雲端＋系統匣依賴（明確不含 torch／mlx 等重型本機推論套件）
  log_info "預先安裝核心雲端與系統匣依賴（win-cloud,desktop）至隨附 Python..."
  "$BIN_RES_DIR/uv" pip install --python "$BUNDLED_PYTHON" --no-cache "$APP_RES_DIR[win-cloud,desktop]"
fi

# 4. 寫入標準 Info.plist（LSUIElement=true，無終端視窗／純選單列系統匣應用）
ESCAPED_VERSION="$(xml_escape "$VERSION")"
ESCAPED_DISPLAY_NAME="$(xml_escape "$APP_DISPLAY_NAME")"
ESCAPED_BUNDLE_ID="$(xml_escape "$BUNDLE_ID")"

log_info "產生 Contents/Info.plist..."
cat > "$CONTENTS_DIR/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleDisplayName</key>
  <string>${ESCAPED_DISPLAY_NAME}</string>
  <key>CFBundleIdentifier</key>
  <string>${ESCAPED_BUNDLE_ID}</string>
  <key>CFBundleExecutable</key>
  <string>${APP_NAME}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${ESCAPED_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${ESCAPED_VERSION}</string>
  <key>LSMinimumSystemVersion</key>
  <string>${MIN_MACOS_VERSION}</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

# 5. 寫入無終端視窗啟動入口 Contents/MacOS/MeetingSTT
log_info "產生 Contents/MacOS/${APP_NAME} 啟動入口..."
cat > "$MACOS_DIR/$APP_NAME" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

# 會議語音轉錄工作台 macOS 無終端視窗啟動入口
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CONTENTS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
RESOURCES_DIR="$CONTENTS_DIR/Resources"
APP_DIR="$RESOURCES_DIR/app"
WEB_DIST_DIR="$RESOURCES_DIR/web_dist"
BIN_DIR="$RESOURCES_DIR/bin"
BUNDLED_PYTHON="$RESOURCES_DIR/python/bin/python3"
BUNDLED_UV="$BIN_DIR/uv"
VERSION_FILE="$RESOURCES_DIR/VERSION"

# 三層分離目錄架構：
#   1. 主程式：$APP_DIR（隨 .app 覆蓋升級）
#   2. 運行期虛擬環境：~/Library/Application Support/MeetingSTT/runtime（跨小版升級保留）
#   3. 使用者資料：~/.config/meeting-stt 與 ~/.local/share/meeting-stt（永不自動刪除）
RUNTIME_DIR="$HOME/Library/Application Support/MeetingSTT/runtime"

APP_VERSION="0.1.0"
if [[ -f "$VERSION_FILE" ]]; then
  APP_VERSION="$(tr -d '[:space:]' < "$VERSION_FILE")"
fi

if [[ -d "$BIN_DIR" ]]; then
  export PATH="$BIN_DIR:$PATH"
fi
export PYTHONUTF8=1

# runtime/.venv 尚未建立前，確保可由隨附 app 目錄匯入 pipeline.desktop.launcher
if [[ -n "${PYTHONPATH:-}" ]]; then
  export PYTHONPATH="$APP_DIR:$PYTHONPATH"
else
  export PYTHONPATH="$APP_DIR"
fi

PYTHON_BIN=""
if [[ -x "$BUNDLED_PYTHON" ]]; then
  PYTHON_BIN="$BUNDLED_PYTHON"
elif [[ -x "$RUNTIME_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$RUNTIME_DIR/.venv/bin/python"
elif command -v python3.12 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3.12)"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  osascript -e 'display alert "找不到可用的 Python 3" message "請重新安裝會議語音轉錄工作台，或確認系統已安裝 Python 3.12 以上版本。" as critical' >/dev/null 2>&1 || true
  exit 1
fi

LAUNCHER_ARGS=(
  -m pipeline.desktop.launcher
  --app-dir "$APP_DIR"
  --static-dir "$WEB_DIST_DIR"
  --bin-dir "$BIN_DIR"
  --runtime-dir "$RUNTIME_DIR"
  --app-version "$APP_VERSION"
)

if [[ -x "$BUNDLED_PYTHON" ]]; then
  LAUNCHER_ARGS+=(--python-path "$BUNDLED_PYTHON")
fi

if [[ -x "$BUNDLED_UV" ]]; then
  LAUNCHER_ARGS+=(--uv-path "$BUNDLED_UV")
fi

exec "$PYTHON_BIN" "${LAUNCHER_ARGS[@]}" ${1+"$@"}
EOF
chmod 755 "$MACOS_DIR/$APP_NAME"

# 驗證 Info.plist 語法與啟動入口腳本語法
if command -v plutil >/dev/null 2>&1; then
  plutil -lint "$CONTENTS_DIR/Info.plist" >/dev/null
fi
bash -n "$MACOS_DIR/$APP_NAME"

# 6. 組裝 DMG 暫存根目錄並以 hdiutil 封裝
log_info "組裝 .dmg 映像檔內容（含 /Applications 替身）..."
copy_tree "$APP_BUNDLE" "$DMG_ROOT/${APP_NAME}.app"
ln -s /Applications "$DMG_ROOT/Applications"

log_info "使用 hdiutil 建立：$DMG_PATH"
rm -f "$DMG_PATH"
hdiutil create \
  -volname "${APP_NAME} ${VERSION}" \
  -srcfolder "$DMG_ROOT" \
  -ov \
  -format UDZO \
  "$DMG_PATH" >/dev/null

[[ -s "$DMG_PATH" ]] || die "建立 .dmg 失敗或檔案為空：$DMG_PATH"

if [[ "$KEEP_APP" -eq 1 ]]; then
  KEPT_APP="$OUT_DIR/${APP_NAME}.app"
  rm -rf "$KEPT_APP"
  copy_tree "$APP_BUNDLE" "$KEPT_APP"
  log_info "已依 --keep-app 保留應用程式套件：$KEPT_APP"
fi

log_info "打包完成：$DMG_PATH"
