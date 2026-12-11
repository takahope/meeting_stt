"""Ticket 24：unverify-alias 取消別名驗證（is_verified → 0），規則替換不再使用。"""
from __future__ import annotations

import contextlib
import io
import json

import pytest


def _setup(tmp_path):
    from pipeline.glossary.repo import open_glossary_repo

    url = f"sqlite:///{tmp_path / 'g.db'}"
    g = open_glossary_repo(url)
    tid = g.add_term("資安", "資安", "zh", status="active")
    g.upsert_alias(tid, "自然", "reference_diff", is_verified=1, created_by="t")
    return url, g, tid


def test_repo_unverify_sets_zero(tmp_path):
    _, g, tid = _setup(tmp_path)
    g.unverify_alias(tid, "自然")
    assert g.get_alias(tid, "自然").is_verified == 0
    g.close()


def test_repo_unverify_missing_raises(tmp_path):
    _, g, tid = _setup(tmp_path)
    with pytest.raises(ValueError):
        g.unverify_alias(tid, "不存在")
    g.close()


def _cli(url, *args):
    from pipeline.glossary.cli import main

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(["--url", url, "--domain", "資安", *args])
    return rc, out.getvalue(), err.getvalue()


def test_cli_unverify_alias(tmp_path):
    url, g, tid = _setup(tmp_path)
    g.close()
    rc, out, _ = _cli(url, "--json", "unverify-alias", "自然")
    assert rc == 0
    assert json.loads(out)["is_verified"] == 0
    from pipeline.glossary.repo import open_glossary_repo

    g = open_glossary_repo(url)
    assert g.get_alias(tid, "自然").is_verified == 0
    g.close()


def test_cli_unverify_not_found_exit_2(tmp_path):
    url, g, _ = _setup(tmp_path)
    g.close()
    rc, _, err = _cli(url, "unverify-alias", "沒有")
    assert rc == 2 and "找不到" in err


def test_unverified_alias_no_longer_replaced(tmp_path):
    from pipeline.glossary.replace import apply_verified_aliases

    _, g, tid = _setup(tmp_path)
    g.unverify_alias(tid, "自然")
    text, _ = apply_verified_aliases("自然人的姓名", g, domain_tag="資安", language="zh")
    g.close()
    assert text == "自然人的姓名"
