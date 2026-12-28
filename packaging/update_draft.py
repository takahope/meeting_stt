"""僅更新指定的 GitHub 草稿，保留手寫內容和其他附件。"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote
from uuid import uuid4

tag = os.getenv("TAG")
sha = os.getenv("GITHUB_SHA")
repo = os.getenv("GITHUB_REPOSITORY")


def api(path, method="GET", **fields):
    args = ["gh", "api", f"repos/{repo}/{path}", "--method", method]
    if "per_page=" in path:
        args += ["--paginate", "--slurp"]
    for key, value in fields.items():
        args += ["-f", f"{key}={value}"]
    result = json.loads(subprocess.check_output(args) or b"null")
    if "--slurp" in args:
        return [item for page in result for item in page]
    return result


def select(releases, allow):
    matches = [r for r in releases if r["tag_name"] == tag]
    if not matches:
        return None
    if any(r["draft"] is not True for r in matches):
        raise RuntimeError(f"{tag} 已公開，請使用新版本號。")
    if len(matches) != 1:
        raise RuntimeError(f"{tag} 有多份草稿，請先至 Releases 確認。")
    if not allow:
        raise RuntimeError(f"{tag} 已有草稿。請手動勾選 publish_release 和 update_draft，或改用新版本號。")
    return matches[0]["id"]


def upload(rid, path, name):
    conn = http.client.HTTPSConnection("uploads.github.com", timeout=600)
    try:
        with path.open("rb") as data:
            conn.request("POST", f"/repos/{repo}/releases/{rid}/assets?name={quote(name)}",
                         body=data, headers={
                             "Authorization": "Bearer " + os.environ["GH_TOKEN"],
                             "User-Agent": "MeetingSTT",
                             "Content-Type": "application/octet-stream",
                             "Content-Length": str(path.stat().st_size),
                         })
            response = conn.getresponse()
            if response.status != 201:
                raise RuntimeError(f"{path.name} 上傳失敗，HTTP {response.status}，請檢查草稿暫存附件。")
            return json.load(response)
    finally:
        conn.close()


def replace(rid, files):
    endpoint = f"releases/{rid}"

    def guard():
        current = api(endpoint)
        if current["draft"] is not True or current["tag_name"] != tag:
            raise RuntimeError("草稿已發布或標籤已變更，停止修改。")
        return current

    def change(asset, name=None):
        guard()
        path = f"releases/assets/{asset}"
        if name is None:
            api(path, "DELETE")
        else:
            api(path, "PATCH", name=name)

    guard()
    old = {a["name"]: a["id"] for a in api(f"{endpoint}/assets?per_page=100")}
    prefix = "ci-" + uuid4().hex + "-"
    staged, backups = {}, {}
    try:
        for path in files:
            guard()
            temp = prefix + "new-" + path.name
            asset = upload(rid, path, temp)
            staged[path.name] = asset["id"]
            if asset["name"] != temp or asset["state"] != "uploaded" or asset["size"] != path.stat().st_size:
                raise RuntimeError(f"{path.name} 上傳結果不符。")
            if asset.get("digest"):
                with path.open("rb") as data:
                    if asset["digest"] != "sha256:" + hashlib.file_digest(data, "sha256").hexdigest():
                        raise RuntimeError(f"{path.name} 校驗失敗。")
        for name, asset in staged.items():
            if name in old:
                change(old[name], prefix + "old-" + name)
                backups[name] = old[name]
            change(asset, name)
        guard()
        api(endpoint, "PATCH", target_commitish=sha)
    except Exception:
        # 僅清除本次新增的附件，舊附件以原 ID 復原。
        for asset in staged.values():
            change(asset)
        for name, asset in backups.items():
            change(asset, name)
        raise
    for asset in backups.values():
        change(asset)
    print(f"已更新草稿 {tag}，保留原標題與說明。")


def main(files):
    release_id = select(api("releases?per_page=100"),
                        os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
                        and os.environ["UPDATE_DRAFT"] == "true")
    if release_id is not None:
        replace(release_id, files)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("updated=true", file=output)



if __name__ == "__main__":
    main([Path(p) for p in sys.argv[1:]])
