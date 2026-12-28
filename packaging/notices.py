"""從安裝目錄產生離線授權，核對兩平台並準備發行附件。只依賴標準庫。"""
import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
LEGAL = ROOT / "licenses"
CACHE = ROOT / "build/media"
APPROVED = json.loads((LEGAL / "python.json").read_text(encoding="utf-8"))
SOURCES = {
    "ffmpeg-9.1.tar.xz": ("https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz",
                          "1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433"),
    "pandoc-3.9.tar.gz": ("https://codeload.github.com/jgm/pandoc/tar.gz/refs/tags/3.9",
                          "d8da16e1ad1f685123fbc1a5a83b74766bcfd939dc6989484822f023bb70438f"),
    "pystray-0.19.5.tar.gz": ("https://codeload.github.com/moses-palmer/pystray/tar.gz/refs/tags/v0.19.5",
                              "2ab6bd15c14b400c9e8271a82c9de8adc0f1a0cacfc14080bdd4fb42bb88ec92"),
    "pypandoc-1.17.tar.gz": ("https://codeload.github.com/JessicaTegner/pypandoc/tar.gz/refs/tags/v1.17",
                             "6fcd5739c2eefec86723df9b6ae4eac2c3918d8bf22b7209adcb5cd1c23d20c1"),
    "uv-0.5.14.tar.gz": ("https://codeload.github.com/astral-sh/uv/tar.gz/refs/tags/0.5.14",
                         "356601e46d5daee7c1f999ca3f23550b2d3f015c8669934af8e425401ddbfd9c"),
}
BASE = {"project.txt", "third-party.txt", "models.txt", "frontend.txt", "fonts.txt"}
REQUIRED = BASE | {"python.txt", "tools.txt", "terms.txt", "index.json", "requirements.txt"}


def verify(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"{path.name} SHA256 不符，請查核來源與版本")


def check_python(name, tag):
    if not tag or APPROVED.get(name) != tag:
        raise ValueError(f"未審查的 Python 授權或套件：{name} {tag!r}")


def python_notices(site):
    texts, versions = [], {}
    for dist in sorted(metadata.distributions(path=[str(site)]), key=lambda d: d.name.lower()):
        name = re.sub(r"[-_.]+", "-", dist.name.lower())
        if name == "meeting-pipeline":
            continue
        info = dist.metadata
        tag = info.get("License-Expression") or info.get("License") or " ".join(
            i.split(" :: ")[-1] for i in info.get_all("Classifier", []) if "License ::" in i)
        check_python(name, tag)
        versions[name] = dist.version
        files = [dist.locate_file(f) for f in dist.files or []
                 if re.match(r"^(licen[cs]e|copying|notice)([.-]|$)", f.name, re.I)]
        files = [p for p in files if p.is_file() and p.resolve().is_relative_to(site.resolve())]
        if not files:
            files = [LEGAL / "python" / f"{name}-{dist.version}.txt"]
            if not files[0].is_file():
                raise ValueError(f"{name} {dist.version} 缺少授權原文")
        texts.append(f"{name} {dist.version} · {tag}\nhttps://pypi.org/project/{name}/{dist.version}/")
        for file in files:
            body = file.read_text(encoding="utf-8-sig")
            if not body.strip():
                raise ValueError(f"{name} 授權文件為空")
            texts.append(body)
    for name, version in {"pypandoc-binary":"1.17", "pystray":"0.19.5"}.items():
        if versions.get(name) != version:
            raise ValueError(f"{name} 缺少相符的原始碼，預期 {version}")
    return "\n\n".join(texts), versions


def run(binary, *args):
    return subprocess.check_output([str(binary), *args], stderr=subprocess.STDOUT,
                                   encoding="utf-8", timeout=30)


def stage(resources, version, out, smoke=False):
    win = sys.platform == "win32"
    platform = "windows" if win else "macos"
    target = resources / "web_dist/licenses"
    target.mkdir(parents=True, exist_ok=True)
    for name in ("LICENSE", "COPYRIGHT", "THIRD_PARTY_NOTICES.md", "MODEL_LICENSES.md"):
        shutil.copyfile(ROOT / name, resources / "app" / name)
    if smoke:
        return
    index = json.loads((target / "index.json").read_text(encoding="utf-8"))
    if {f["file"] for f in index["files"]} != BASE:
        raise ValueError("請重新建置前端授權文件")
    for name in BASE:
        if not (target / name).read_text(encoding="utf-8").strip():
            raise ValueError(f"網頁聲明缺失 {name}")
    index["version"] = version
    index["platform"] = platform
    lib = resources / "python" / ("Lib" if win else "lib/python3.12")
    site = lib / "site-packages"
    python, versions = python_notices(site)
    python_license = resources / "python/LICENSE.txt" if win else lib / "LICENSE.txt"
    python = python_license.read_text(encoding="utf-8") + "\n\n" + python
    suffix = ".exe" if win else ""
    tools = []
    for name in ["ffmpeg", "ffprobe"]:
        exe = resources / "bin" / (name + suffix)
        banner = run(exe, "-version")
        terms = run(exe, "-hide_banner", "-L")
        if "--enable-nonfree" in banner:
            raise ValueError("不接受 nonfree 建置")
        if not banner.startswith(name + " version 9.1 ") or "Lesser General Public" not in terms:
            raise ValueError(f"{name} 與 CI 來源不符，請使用 packaging/build_ffmpeg.sh 的產物")
        tools.extend([banner, terms])
    uv = run(resources / "bin" / ("uv" + suffix), "--version")
    pandoc = run(site / "pypandoc/files" / ("pandoc" + suffix), "--version")
    if uv.split()[1] != "0.5.14" or pandoc.split()[1] != "3.9":
        raise ValueError("請先核對 uv 或 Pandoc 的原始碼版本")
    tools.extend([uv, pandoc])
    terms = "\n\n".join(f"{p.name}\n{p.read_text(encoding='utf-8-sig')}"
                         for p in sorted(LEGAL.rglob("*.txt")))
    for name, title, body in [
        ("python.txt", "Python 與桌面套件", python),
        ("tools.txt", "執行工具版本與編譯資訊", "\n".join(tools)),
        ("terms.txt", "完整授權條款與補充聲明", terms),
    ]:
        (target / name).write_text(body, encoding="utf-8")
        index["files"].append(dict(file=name, title=title))
    (target / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    (target / "requirements.txt").write_text("".join(f"{k}=={v}\n" for k,v in versions.items()), encoding="utf-8")
    out.mkdir(parents=True, exist_ok=True)
    with ZipFile(out / f"{platform}-notices.zip", "w", ZIP_DEFLATED) as z:
        for name in sorted(REQUIRED):
            z.write(target / name, name)
        # certifi 的 MPL 檔案依實際安裝版本取用，避免把模型或使用者資料混入。
        for file in sorted((site / "certifi").iterdir()):
            if file.suffix in {".py", ".pem"}:
                z.write(file, "certifi/" + file.name)


def release(directory, version):
    for platform in ("windows", "macos"):
        if not (directory / f"{platform}-notices.zip").is_file():
            raise ValueError(f"缺少 {platform} 的授權附件")
    cache = CACHE
    cache.mkdir(parents=True, exist_ok=True)
    prefix = f"MeetingSTT-{version}"
    with ZipFile(directory / (prefix + "-Licenses.zip"), "w", ZIP_DEFLATED) as notices, \
         ZipFile(directory / (prefix + "-ThirdParty-Sources.zip"), "w", ZIP_DEFLATED) as sources:
        for platform in ["windows", "macos"]:
            archive = directory / f"{platform}-notices.zip"
            with ZipFile(archive) as z:
                meta = json.loads(z.read("index.json"))
                if meta["platform"] != platform or meta["version"] != version:
                    raise ValueError("授權附件的平台或版本不符")
                for name in sorted(REQUIRED):
                    body = z.read(name)
                    if not body.strip():
                        raise ValueError(f"{platform} {name} 為空")
                    notices.writestr(f"{platform}/{name}", body)
                if "certifi/cacert.pem" not in z.namelist():
                    raise ValueError("缺少 certifi 憑證來源")
                for name in z.namelist():
                    if re.fullmatch(r"certifi/[\w.-]+\.(py|pem)", name):
                        sources.writestr(f"{platform}/{name}", z.read(name))
                for name in ["tools.txt", "requirements.txt", "python.txt"]:
                    sources.writestr(f"{platform}/{name}", z.read(name))
        for name, (url, checksum) in SOURCES.items():
            path = cache / name
            if not path.exists():
                tmp = path.with_suffix(".part")
                subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(tmp), url], check=True)
                verify(tmp, checksum)
                tmp.replace(path)
            verify(path, checksum)
            sources.write(path, name)
        sources.writestr("sources.json", json.dumps(SOURCES, indent=2))
        for path in sorted(LEGAL.rglob("*")):
            if path.is_file() and path.suffix in {".txt", ".json"}:
                sources.write(path, path.relative_to(ROOT).as_posix())
        for name in ["LICENSE", "COPYRIGHT", "MODEL_LICENSES.md", "THIRD_PARTY_NOTICES.md",
                     "pyproject.toml", "packaging/notices.py", "packaging/audit_desktop.py",
                     "packaging/build_ffmpeg.sh", "packaging/macos/build_dmg.sh", "packaging/windows/MeetingSTT.iss",
                     "packaging/windows/build_installer.ps1", ".github/workflows/build-installers.yml",
                     "docs/notes/desktop-installer-guide.md", "packaging/desktop-constraints.txt"]:
            sources.write(ROOT / name, name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["stage", "release"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("version")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._+-]*", args.version):
        parser.error("版本格式錯誤")
    if args.action == "stage":
        stage(args.directory, args.version, args.out, args.smoke)
    else:
        release(args.directory, args.version)
