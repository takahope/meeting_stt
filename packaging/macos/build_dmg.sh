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

# 預設釘選之 Apple Silicon (arm64) 工具鏈版本（與 Windows build_installer.ps1 對齊；可透過 CLI 參數覆寫）
DEFAULT_PYTHON_STANDALONE_VERSION="3.12.8"
DEFAULT_PYTHON_STANDALONE_TAG="20250106"
DEFAULT_PYTHON_STANDALONE_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${DEFAULT_PYTHON_STANDALONE_TAG}/cpython-${DEFAULT_PYTHON_STANDALONE_VERSION}%2B${DEFAULT_PYTHON_STANDALONE_TAG}-aarch64-apple-darwin-install_only.tar.gz"
DEFAULT_UV_VERSION="0.5.14"

PYTHON_STANDALONE_URL="$DEFAULT_PYTHON_STANDALONE_URL"
PYTHON_SHA256=""
UV_VERSION="$DEFAULT_UV_VERSION"
UV_SHA256=""
FFMPEG_BIN=""
FFMPEG_SHA256=""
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
  --python-sha256 <HASH>         驗證 python-build-standalone 壓縮檔 SHA-256
  --uv-version <VER>             指定下載之 uv 版本號（預設：0.5.14）
  --uv-sha256 <HASH>             驗證 uv 壓縮檔 SHA-256
  --ffmpeg-bin <PATH>            指定要隨附的 ffmpeg 執行檔路徑
  --ffmpeg-sha256 <HASH>         驗證 ffmpeg 執行檔 SHA-256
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

assert_file_sha256() {
  local file_path="$1"
  local expected_sha256="$2"
  local label="$3"

  command -v shasum >/dev/null 2>&1 || die "找不到 shasum，無法驗證 $label 之 SHA-256 校驗碼。"
  local actual=""
  actual="$(shasum -a 256 "$file_path" | awk '{print tolower($1)}')"
  log_info "$label SHA-256: $actual"

  if [[ -n "${expected_sha256//[[:space:]]/}" ]]; then
    local expected=""
    expected="$(printf '%s' "$expected_sha256" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
    if [[ "$actual" != "$expected" ]]; then
      rm -f "$file_path"
      die "${label} SHA-256 校驗失敗！預期 ${expected}，實際 ${actual}。"
    fi
    log_info "$label SHA-256 校驗通過。"
  else
    log_warn "未指定 $label 之 SHA-256 預期值，建議正式發行時傳入校驗碼以鎖定產物。"
  fi
}

download_file() {
  local url="$1"
  local dst="$2"
  local expected_sha256="${3:-}"
  local label="${4:-下載檔案}"
  command -v curl >/dev/null 2>&1 || die "找不到 curl，無法下載外部相依工具。"
  log_info "正在下載：$url"
  curl -fSL --retry 3 --retry-delay 2 -o "$dst" "$url"
  assert_file_sha256 "$dst" "$expected_sha256" "$label"
}

sync_staged_pyproject_version() {
  local pyproject_path="$1"
  local target_version="$2"
  [[ -f "$pyproject_path" ]] || return 0
  command -v python3 >/dev/null 2>&1 || {
    log_warn "找不到 python3，略過同步暫存區 pyproject.toml 版本號。"
    return 0
  }
  python3 - "$pyproject_path" "$target_version" <<'PYEOF'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
version = sys.argv[2]
pep440 = re.compile(
    r"^\d+(\.\d+)*((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?(\+[A-Za-z0-9]+(\.[A-Za-z0-9]+)*)?$"
)
if not pep440.match(version):
    print(f"[WARN] 版本號 {version} 非標準 PEP 440 格式，保留暫存區 pyproject.toml 原版本號。", file=sys.stderr)
    raise SystemExit(0)

text = path.read_text(encoding="utf-8")
updated, count = re.subn(
    r'(?ms)(^\[project\][^\[]*?^version\s*=\s*")[^"]+(")',
    rf"\g<1>{version}\g<2>",
    text,
    count=1,
)
if count == 1:
    path.write_text(updated, encoding="utf-8")
    print(f"[INFO] 已同步暫存區 pyproject.toml 版本號：{version}")
else:
    print("[WARN] 未於暫存區 pyproject.toml 找到 [project] version 欄位，未變更。", file=sys.stderr)
PYEOF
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
    --python-sha256)
      require_value "$1" "$#"
      PYTHON_SHA256="$2"
      shift 2
      ;;
    --uv-version)
      require_value "$1" "$#"
      UV_VERSION="$2"
      shift 2
      ;;
    --uv-sha256)
      require_value "$1" "$#"
      UV_SHA256="$2"
      shift 2
      ;;
    --ffmpeg-bin)
      require_value "$1" "$#"
      FFMPEG_BIN="$2"
      shift 2
      ;;
    --ffmpeg-sha256)
      require_value "$1" "$#"
      FFMPEG_SHA256="$2"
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
  local exit_status=$?
  if [[ "$CLEANUP_WORK_DIR" -eq 1 && -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
    rm -rf "$WORK_DIR"
  fi
  return "$exit_status"
}
trap cleanup EXIT

APP_BUNDLE="$WORK_DIR/${APP_NAME}.app"
CONTENTS_DIR="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_DIR="$CONTENTS_DIR/Resources"
APP_RES_DIR="$RESOURCES_DIR/app"
WEB_DIST_RES_DIR="$RESOURCES_DIR/web_dist"
BIN_RES_DIR="$RESOURCES_DIR/bin"
LIB_RES_DIR="$RESOURCES_DIR/lib"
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
  --exclude 'eval_runs/' \
  --exclude 'secrets.toml' \
  --exclude '.env' \
  --exclude '.env.*' \
  --exclude '*.m4a' \
  --exclude '*.mp3' \
  --exclude '*.mp4' \
  --exclude '*.wav' \
  --exclude '*.srt' \
  --exclude '*.docx' \
  --exclude '*_transcript.md' \
  --exclude '*_summary.md' \
  --exclude '*_summary_*.md' \
  --exclude '*_raw_asr.json' \
  --exclude '*_eval*.json' \
  --exclude '*.tmp' \
  "$REPO_ROOT/pipeline" "$APP_RES_DIR/"

rsync -a \
  "$REPO_ROOT/LICENSE" \
  "$REPO_ROOT/meeting_pipeline.py" \
  "$REPO_ROOT/pyproject.toml" \
  "$APP_RES_DIR/"

# 僅更新暫存區 pyproject.toml 版本號，不更動受版控的原始檔
sync_staged_pyproject_version "$APP_RES_DIR/pyproject.toml" "$VERSION"

printf '%s\n' "$VERSION" > "$RESOURCES_DIR/VERSION"

# 3. 準備隨附二進位工具（ffmpeg / ffprobe / uv）與獨立 Python 3.12
extract_non_system_deps() {
  local mach_o="$1"
  otool -L "$mach_o" | tail -n +2 | awk '{print $1}' | grep -E '^(/opt/homebrew/|/usr/local/)' || true
}

bundle_portable_binary() {
  local label="$1"
  local src_path="$2"
  local dst_path="$3"

  install_executable "$src_path" "$dst_path"

  if ! command -v otool >/dev/null 2>&1 || ! command -v install_name_tool >/dev/null 2>&1; then
    log_warn "找不到 otool 或 install_name_tool，略過 $label 動態函式庫可攜性重寫。"
    return 0
  fi

  local initial_deps=""
  initial_deps="$(extract_non_system_deps "$dst_path")"
  if [[ -z "$initial_deps" ]]; then
    log_info "$label 無 /opt/homebrew 或 /usr/local 動態相依，已可直接隨附。"
    return 0
  fi

  log_info "偵測到 $label 連結至 Homebrew／/usr/local 動態函式庫，開始遞迴複製並重寫 install name..."
  mkdir -p "$LIB_RES_DIR"

  python3 - "$dst_path" "$LIB_RES_DIR" <<'PYEOF'
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

main_bin = Path(sys.argv[1])
lib_dir = Path(sys.argv[2])
prefix_re = re.compile(r"^(/opt/homebrew/|/usr/local/)")

def list_non_system_deps(target: Path) -> list[str]:
    out = subprocess.check_output(["otool", "-L", str(target)], text=True, errors="replace")
    deps: list[str] = []
    for line in out.splitlines()[1:]:
        dep = line.strip().split(" (", 1)[0].strip()
        if dep and prefix_re.match(dep):
            deps.append(dep)
    return deps

def ensure_writable(path: Path) -> None:
    mode = path.stat().st_mode
    if not (mode & stat.S_IWUSR):
        path.chmod(mode | stat.S_IWUSR)

copied_by_name: dict[str, Path] = {}
queue: list[tuple[Path, bool]] = [(main_bin, True)]
processed: set[Path] = set()

while queue:
    current, is_main = queue.pop(0)
    resolved_current = current.resolve()
    if resolved_current in processed:
        continue
    processed.add(resolved_current)

    deps = list_non_system_deps(current)
    changes: list[tuple[str, str]] = []
    for dep in deps:
        dep_path = Path(dep)
        if not dep_path.exists():
            print(f"[ERROR] 找不到動態函式庫相依檔案：{dep}（被 {current} 引用）", file=sys.stderr)
            raise SystemExit(1)
        real_dep = dep_path.resolve()
        # 統一使用被引用名稱作為檔名，避免同庫別名重複複製
        lib_name = dep_path.name
        dst_lib = lib_dir / lib_name
        if lib_name not in copied_by_name:
            if not dst_lib.exists():
                shutil.copy2(real_dep, dst_lib)
                ensure_writable(dst_lib)
                subprocess.check_call(["install_name_tool", "-id", f"@loader_path/{lib_name}", str(dst_lib)])
            copied_by_name[lib_name] = dst_lib
            queue.append((dst_lib, False))
        new_ref = f"@loader_path/../lib/{lib_name}" if is_main else f"@loader_path/{lib_name}"
        changes.append((dep, new_ref))

    if changes:
        ensure_writable(current)
        cmd = ["install_name_tool"]
        for old_ref, new_ref in changes:
            cmd.extend(["-change", old_ref, new_ref])
        cmd.append(str(current))
        subprocess.check_call(cmd)

# 嚴格複驗：主執行檔與所有隨附 dylib 皆不得殘留 /opt/homebrew/ 或 /usr/local/ 參照
targets_to_verify = [main_bin, *sorted(lib_dir.glob("*.dylib"))]
leaks: list[str] = []
for target in targets_to_verify:
    remaining = list_non_system_deps(target)
    if remaining:
        leaks.append(f"{target.name}: {', '.join(remaining)}")

if leaks:
    print("[ERROR] 動態函式庫可攜性複驗失敗，仍殘留非系統路徑參照：", file=sys.stderr)
    for leak in leaks:
        print(f"  - {leak}", file=sys.stderr)
    raise SystemExit(1)

print(f"[INFO] 已完成 {main_bin.name} 可攜性重寫（共隨附 {len(copied_by_name)} 個動態函式庫，複驗通過）。")
PYEOF

  if command -v codesign >/dev/null 2>&1; then
    for dylib_file in "$LIB_RES_DIR"/*.dylib; do
      if [[ -f "$dylib_file" ]]; then
        codesign --force --sign - "$dylib_file" >/dev/null
      fi
    done
    codesign --force --sign - "$dst_path" >/dev/null
  fi
}

bundle_optional_binary() {
  local label="$1"
  local explicit_path="$2"
  local dest_name="$3"
  local portable="${4:-0}"
  local expected_sha256="${5:-}"
  local required="${6:-0}"
  local src_path=""

  if [[ -n "$explicit_path" ]]; then
    [[ -x "$explicit_path" ]] || die "指定的 ${label} 執行檔不存在或無法執行：${explicit_path}"
    log_info "隨附指定 ${label}：${explicit_path}"
    src_path="$explicit_path"
  elif [[ "$SMOKE_MODE" -eq 1 ]]; then
    log_info "煙霧驗證模式：略過自動下載／複製 ${label}。"
    return 0
  else
    local host_path=""
    host_path="$(command -v "$dest_name" 2>/dev/null || true)"
    if [[ -n "$host_path" ]]; then
      log_info "隨附系統 ${label}：${host_path}"
      src_path="$host_path"
    elif [[ "$required" -eq 1 ]]; then
      die "找不到 ${label}。請透過 --${dest_name}-bin <PATH> 指定，或先執行：brew install ffmpeg"
    else
      return 1
    fi
  fi

  if [[ -n "${expected_sha256//[[:space:]]/}" ]]; then
    assert_file_sha256 "$src_path" "$expected_sha256" "$label"
  fi

  if [[ "$portable" -eq 1 ]]; then
    bundle_portable_binary "$label" "$src_path" "$BIN_RES_DIR/$dest_name"
  else
    install_executable "$src_path" "$BIN_RES_DIR/$dest_name"
  fi
  return 0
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
    download_file "$UV_URL" "$UV_ARCHIVE" "$UV_SHA256" "uv"
    tar -xzf "$UV_ARCHIVE" -C "$UV_EXTRACT_DIR"
    EXTRACTED_UV="$(find "$UV_EXTRACT_DIR" -type f -name uv | head -n 1 || true)"
    [[ -n "$EXTRACTED_UV" ]] || die "解壓 uv 壓縮檔後找不到 uv 執行檔。"
    install_executable "$EXTRACTED_UV" "$BIN_RES_DIR/uv"
  fi

  if [[ -z "$FFMPEG_BIN" && -z "$FFPROBE_BIN" ]]; then
    bash "$REPO_ROOT/packaging/build_ffmpeg.sh"
    FFMPEG_BIN="$REPO_ROOT/build/media/ffmpeg"
    FFPROBE_BIN="$REPO_ROOT/build/media/ffprobe"
  fi
  # ffmpeg / ffprobe（直接以 required=1 呼叫，避免 `if !` 抑制函式內 set -e）
  bundle_optional_binary "ffmpeg" "$FFMPEG_BIN" "ffmpeg" 1 "$FFMPEG_SHA256" 1
  bundle_optional_binary "ffprobe" "$FFPROBE_BIN" "ffprobe" 1 "" 1

  # python-build-standalone (aarch64-apple-darwin)
  PY_ARCHIVE="$WORK_DIR/python-standalone-aarch64-apple-darwin.tar.gz"
  PY_EXTRACT_DIR="$WORK_DIR/python_extract"
  mkdir -p "$PY_EXTRACT_DIR"
  download_file "$PYTHON_STANDALONE_URL" "$PY_ARCHIVE" "$PYTHON_SHA256" "python-build-standalone"
  tar -xzf "$PY_ARCHIVE" -C "$PY_EXTRACT_DIR"
  [[ -d "$PY_EXTRACT_DIR/python" ]] || die "解壓 python-build-standalone 後找不到 python/ 目錄。"
  rm -rf "$PYTHON_RES_DIR"
  mv "$PY_EXTRACT_DIR/python" "$PYTHON_RES_DIR"

  BUNDLED_PYTHON="$PYTHON_RES_DIR/bin/python3"
  [[ -x "$BUNDLED_PYTHON" ]] || die "隨附獨立 Python 執行檔不存在或不可執行：$BUNDLED_PYTHON"

  # 預先安裝核心雲端＋系統匣依賴（明確不含 torch／mlx 等重型本機推論套件）
  log_info "預先安裝核心雲端與系統匣依賴（win-cloud,desktop）至隨附 Python..."
  "$BIN_RES_DIR/uv" pip install --python "$BUNDLED_PYTHON" --no-cache "pip>=26.2" -c "$REPO_ROOT/packaging/desktop-constraints.txt" "$APP_RES_DIR[win-cloud,desktop]"
fi

if [[ "$SMOKE_MODE" -eq 1 ]]; then
  python3 "$REPO_ROOT/packaging/notices.py" stage "$RESOURCES_DIR" "$VERSION" --smoke
else
  "$BUNDLED_PYTHON" -I -B "$REPO_ROOT/packaging/notices.py" stage "$RESOURCES_DIR" "$VERSION" --out "$OUT_DIR"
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
#   1. 主程式：${APP_DIR}（隨 .app 覆蓋升級）
#   2. 運行期虛擬環境：~/Library/Application Support/MeetingSTT/runtime（跨小版升級保留）
#   3. 使用者資料：~/.config/meeting-stt 與 ~/.local/share/meeting-stt（永不自動刪除）
RUNTIME_DIR="$HOME/Library/Application Support/MeetingSTT/runtime"

APP_VERSION="0.1.0"
if [[ -f "$VERSION_FILE" ]]; then
  APP_VERSION="$(tr -d '[:space:]' < "$VERSION_FILE")"
fi

if [[ -d "$BIN_DIR" ]]; then
  export PATH="$BIN_DIR:${PATH:-}"
fi
export PYTHONUTF8=1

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
  LAUNCHER_ARGS+=(--base-python-path "$BUNDLED_PYTHON")
fi

if [[ -x "$BUNDLED_UV" ]]; then
  LAUNCHER_ARGS+=(--uv-path "$BUNDLED_UV")
fi

# 僅於啟動 launcher 行程時內聯注入 PYTHONPATH="$APP_DIR"，避免全域污染後端 .venv 匯入解析
LAUNCHER_PYTHONPATH="$APP_DIR"
if [[ -n "${PYTHONPATH:-}" ]]; then
  LAUNCHER_PYTHONPATH="$APP_DIR:$PYTHONPATH"
fi

exec env PYTHONPATH="$LAUNCHER_PYTHONPATH" "$PYTHON_BIN" "${LAUNCHER_ARGS[@]}" ${1+"$@"}
EOF
chmod 755 "$MACOS_DIR/$APP_NAME"

# 驗證 Info.plist 語法與啟動入口腳本語法
if command -v plutil >/dev/null 2>&1; then
  plutil -lint "$CONTENTS_DIR/Info.plist" >/dev/null
fi
bash -n "$MACOS_DIR/$APP_NAME"

# 進行 ad-hoc 程式碼簽署，避免 Apple Silicon 將未簽署套件誤判為「已損毀」
if command -v codesign >/dev/null 2>&1; then
  log_info "執行 ad-hoc 程式碼簽署（codesign --force --deep --sign -）..."
  codesign --force --deep --sign - "$APP_BUNDLE"
else
  log_warn "找不到 codesign，略過 ad-hoc 簽署。"
fi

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
