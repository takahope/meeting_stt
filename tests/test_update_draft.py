"""以記憶體模擬 GitHub，測試草稿更新與失敗復原。"""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("draft", Path(__file__).parents[1] / "packaging/update_draft.py")
draft = importlib.util.module_from_spec(spec)
spec.loader.exec_module(draft)


@pytest.fixture
def repo(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(draft, "tag", "v1")
    monkeypatch.setattr(draft, "sha", "new")
    files = [Path("app.exe"), Path("checksums.txt")]
    for path in files:
        path.write_bytes(b"new")
    release = dict(id=1, tag_name="v1", draft=True, target_commitish="old", body="手寫", name="標題")
    assets = {1: "app.exe", 2: "manual.pdf"}
    calls = []

    def api(path, method="GET", **fields):
        if method != "GET":
            calls.append((method, path, fields))
        if path.startswith("releases/1/assets"):
            return [dict(id=i, name=n) for i, n in assets.items()]
        if path == "releases/1":
            release.update(fields)
            return release.copy()
        if path.startswith("releases/assets/"):
            i = int(path.split("/")[-1])
            if method == "DELETE":
                del assets[i]
            else:
                assert fields["name"] not in assets.values()
                assets[i] = fields["name"]
            return {}
        raise AssertionError(path)

    def upload(rid, path, name):
        i = max(assets) + 1
        assets[i] = name
        return dict(id=i, name=name, state="uploaded", size=path.stat().st_size)

    monkeypatch.setattr(draft, "api", api)
    monkeypatch.setattr(draft, "upload", upload)
    return release, assets, files, calls


def test_create_or_refuse(repo):
    release, _, _, calls = repo
    assert draft.select([], False) is None
    assert draft.select([release], True) == 1
    for matches, allow in [([release], False), ([release, release], True),
                            ([dict(release, draft=False, prerelease=True)], True),
                            ([dict(release, draft=False)], True)]:
        with pytest.raises(RuntimeError):
            draft.select(matches, allow)
    assert not calls


def test_update(repo):
    release, assets, files, _ = repo
    draft.replace(1, files)
    assert assets == {2: "manual.pdf", 3: "app.exe", 4: "checksums.txt"}
    assert release == dict(id=1, tag_name="v1", draft=True, target_commitish="new", body="手寫", name="標題")


@pytest.mark.parametrize("stage", ["upload", "rename", "target"])
def test_restore(repo, monkeypatch, stage):
    release, assets, files, _ = repo
    api, upload = draft.api, draft.upload

    def fail_upload(rid, path, name):
        if stage == "upload" and path == files[-1]:
            raise RuntimeError
        return upload(rid, path, name)

    def fail_api(path, method="GET", **fields):
        if stage == "rename" and fields.get("name") == files[-1].name:
            raise RuntimeError
        if stage == "target" and "target_commitish" in fields:
            raise RuntimeError
        return api(path, method, **fields)

    monkeypatch.setattr(draft, "api", fail_api)
    monkeypatch.setattr(draft, "upload", fail_upload)
    with pytest.raises(RuntimeError):
        draft.replace(1, files)
    assert assets == {1: "app.exe", 2: "manual.pdf"}
    assert release["target_commitish"] == "old"


def test_published_during_build(repo):
    release, _, files, calls = repo
    release["draft"] = False
    with pytest.raises(RuntimeError):
        draft.replace(1, files)
    assert not calls


def test_bad_digest_preserves_previous_files(repo, monkeypatch):
    _, assets, files, _ = repo
    upload = draft.upload

    def corrupt(*args):
        return dict(upload(*args), digest="sha256:incorrect")

    monkeypatch.setattr(draft, "upload", corrupt)
    with pytest.raises(RuntimeError, match="校驗失敗"):
        draft.replace(1, files)
    assert assets == {1: "app.exe", 2: "manual.pdf"}


def test_manual_opt_in_only(repo, monkeypatch, tmp_path):
    release, assets, files, _ = repo
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("UPDATE_DRAFT", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    api = draft.api
    monkeypatch.setattr(draft, "api", lambda path, *args, **kw:
                        [release] if path.startswith("releases?") else api(path, *args, **kw))
    with pytest.raises(RuntimeError, match="手動"):
        draft.main(files)
    assert not output.exists() and assets[1] == "app.exe"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    draft.main(files)
    assert output.read_text() == "updated=true\n"
