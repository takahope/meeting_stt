#!/usr/bin/env bash
# 從同一份未修改的原始碼編譯獨立工具，停用選用的外部編碼器。
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/media
cd build/media
src=ffmpeg-9.1.tar.xz
if [[ ! -f "$src" ]]; then
  curl -fL --retry 3 "https://ffmpeg.org/releases/$src" -o "$src.part"
  mv "$src.part" "$src"
fi
expected=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
if command -v sha256sum >/dev/null; then actual=$(sha256sum "$src"); else actual=$(shasum -a 256 "$src"); fi
[[ "${actual%% *}" == "$expected" ]] || { echo "FFmpeg SHA256 不符" >&2; exit 1; }
work=$(mktemp -d "$PWD/compiler.XXXXXXXX")
tar -xf "$src" -C "$work"
cd "$work/ffmpeg-9.1"
flags=()
case "$(uname -s)" in
  MINGW*|MSYS*) flags+=(--disable-x86asm --extra-ldflags=-static) ;;
esac
./configure --disable-autodetect --disable-shared --enable-static --disable-debug \
  --disable-ffplay --disable-doc --disable-network --disable-avdevice \
  --disable-encoders --enable-encoder=pcm_s16le --enable-encoder=aac \
  ${flags[@]+"${flags[@]}"}
# 由 FFmpeg Makefile 依 EXESUF 決定目標名稱（Windows 需要 .exe）。
make -j"${JOBS:-4}" all
for tool in ffmpeg ffprobe; do
  suffix=
  if [[ -f "$tool.exe" ]]; then suffix=.exe; fi
  cp "$tool$suffix" "../../$tool$suffix"
done
cp ffbuild/config.sh ../../config.sh.txt
