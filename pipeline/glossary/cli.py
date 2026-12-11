"""
詞庫管理 CLI。

使用方式：
  python -m pipeline.glossary [--url URL] [--user USER] [--json] <子指令> [引數]

子指令：
  import <csv>   匯入 CSV 種子詞庫
  list           列出詞條
  add            新增詞條
  stats          顯示統計

選項：
  --url URL      資料庫 URL（sqlite:///path 或 postgresql://...）
                 優先序：--url > 環境變數 MEETING_GLOSSARY_URL > meeting_stt.toml 的 glossary_url
  --user USER    建立者帳號（預設 system）
  --json         stdout 只輸出一個 JSON 物件；進度與錯誤訊息至 stderr
  --domain TAG   領域標籤（import/list/add 使用，預設 general）
  --language L   語言代碼（預設 zh）

結束碼：
  0  成功
  1  執行期錯誤（如匯入有誤）
  2  引數或設定錯誤
"""

from __future__ import annotations

import json
import os
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path
from typing import Any


# ── 設定讀取 ─────────────────────────────────────────────────────────────


def _read_toml_glossary_url() -> str | None:
    """從 meeting_stt.toml 讀取 glossary_url（依序：./、~/.config/meeting-stt/）。"""
    candidates = [
        Path("meeting_stt.toml"),
        Path.home() / ".config" / "meeting-stt" / "config.toml",
    ]
    for path in candidates:
        if path.exists():
            try:
                import tomllib  # Python 3.11+
            except ImportError:
                try:
                    import tomli as tomllib  # type: ignore[no-redef]
                except ImportError:
                    continue
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
                url = data.get("glossary_url")
                if url:
                    return str(url)
            except Exception:
                pass
    return None


def _resolve_url(args: Namespace) -> str | None:
    """解析 --url → env → toml 的優先序。"""
    if getattr(args, "url", None):
        return args.url
    env = os.environ.get("MEETING_GLOSSARY_URL")
    if env:
        return env
    return _read_toml_glossary_url()


# ── 子指令：import ─────────────────────────────────────────────────────────


def _cmd_import(args: Namespace, use_json: bool) -> int:
    from pipeline.glossary.importer import import_csv
    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL。請使用 --url、MEETING_GLOSSARY_URL 環境變數或 meeting_stt.toml")
        return 2

    csv_path = Path(args.csv_file)
    if not csv_path.exists():
        _err(f"找不到 CSV 檔：{csv_path}")
        return 2

    repo = open_glossary_repo(url)
    try:
        result = import_csv(
            repo,
            csv_path,
            domain_tag=args.domain,
            language=args.language,
            created_by=args.user,
        )
    finally:
        repo.close()

    output: dict[str, Any] = {
        "action": "import",
        "csv": str(csv_path),
        "domain": args.domain,
        "terms_added": result.terms_added,
        "terms_skipped": result.terms_skipped,
        "aliases_added": result.aliases_added,
        "errors": result.errors,
    }
    if use_json:
        print(json.dumps(output, ensure_ascii=False))
    else:
        print(
            f"匯入完成：新增詞條 {result.terms_added} 筆，"
            f"別名 {result.aliases_added} 筆，"
            f"跳過 {result.terms_skipped} 筆",
            file=sys.stderr,
        )
        if result.errors:
            for e in result.errors:
                _err(f"  警告：{e}")

    return 1 if result.errors else 0


# ── 子指令：list ───────────────────────────────────────────────────────────


def _cmd_list(args: Namespace, use_json: bool) -> int:
    # --pending 走獨立路徑
    if getattr(args, "pending", False):
        return _cmd_list_pending(args, use_json)

    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2

    repo = open_glossary_repo(url)
    try:
        terms = repo.list_terms(
            domain_tag=args.domain if args.domain != "general" else None,
            language=args.language if args.language else None,
            status=getattr(args, "status", None),
        )
    finally:
        repo.close()

    if use_json:
        output = {
            "terms": [
                {
                    "id": t.id,
                    "canonical_term": t.canonical_term,
                    "domain_tag": t.domain_tag,
                    "language": t.language,
                    "phonetic_pinyin": t.phonetic_pinyin,
                    "status": t.status,
                    "hit_count": t.hit_count,
                    "priority_weight": t.priority_weight,
                    "description": t.description,
                    "created_by": t.created_by,
                }
                for t in terms
            ],
            "total": len(terms),
        }
        print(json.dumps(output, ensure_ascii=False))
    else:
        for t in terms:
            print(
                f"[{t.id}] {t.canonical_term}  ({t.domain_tag}/{t.language})"
                f"  {t.status}  命中:{t.hit_count}  {t.description[:40]}"
            )
        print(f"共 {len(terms)} 筆", file=sys.stderr)
    return 0


# ── 子指令：add ────────────────────────────────────────────────────────────


def _cmd_add(args: Namespace, use_json: bool) -> int:
    from pipeline.glossary.phonetic import to_pinyin
    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2

    if not getattr(args, "term", None):
        _err("請提供 --term 標準詞")
        return 2

    pinyin = to_pinyin(args.term)
    repo = open_glossary_repo(url)
    try:
        term_id = repo.add_term(
            args.term,
            args.domain,
            args.language,
            phonetic_pinyin=pinyin,
            description=getattr(args, "description", "") or "",
            created_by=args.user,
        )
    finally:
        repo.close()

    output = {
        "action": "add",
        "term_id": term_id,
        "canonical_term": args.term,
        "domain": args.domain,
        "language": args.language,
        "phonetic_pinyin": pinyin,
    }
    if use_json:
        print(json.dumps(output, ensure_ascii=False))
    else:
        print(
            f"已新增詞條 [{term_id}] {args.term}  ({args.domain}/{args.language})",
            file=sys.stderr,
        )
    return 0


# ── 子指令：export-prompts ────────────────────────────────────────────────


def _cmd_export_prompts(args: Namespace, use_json: bool) -> int:
    """編譯並輸出 asr_prompts.json（Stage 1 提示詞）。"""
    from pipeline.glossary.prompts import build_pre_asr_prompts
    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL。請使用 --url、MEETING_GLOSSARY_URL 環境變數或 meeting_stt.toml")
        return 2

    repo = open_glossary_repo(url)
    try:
        asr_prompts = build_pre_asr_prompts(
            repo=repo,
            domain_tag=args.domain,
            language=args.language,
            limit=getattr(args, "limit", 30),
        )
    finally:
        repo.close()

    json_text = asr_prompts.to_json()

    output_path = getattr(args, "output", None)
    if output_path:
        Path(output_path).write_text(json_text, encoding="utf-8")
        print(f"已寫出：{output_path}（{len(asr_prompts.terms)} 個詞條）", file=sys.stderr)

    if use_json or not output_path:
        print(json_text)

    return 0


# ── 子指令：revoke ─────────────────────────────────────────────────────────


def _cmd_revoke(args: Namespace, use_json: bool) -> int:
    """撤回指定使用者自動回寫的別名（軌道 A）。"""
    from datetime import datetime

    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2

    created_by: str = args.user
    since_dt: datetime | None = None
    if getattr(args, "since", None):
        try:
            since_dt = datetime.fromisoformat(args.since)
        except ValueError:
            _err(f"--since 格式錯誤（請用 YYYY-MM-DD）：{args.since!r}")
            return 2

    source: str = getattr(args, "source", "llm_auto")

    repo = open_glossary_repo(url)
    try:
        if args.dry_run:
            # Dry-run：列出將被刪除的別名，不真正刪除
            aliases_to_remove: list[Any] = _list_revocable_aliases(
                repo, created_by=created_by, since=since_dt, source=source
            )
            if use_json:
                print(json.dumps(
                    [{"alias_text": a.alias_text, "term_id": a.term_id, "last_seen_at": a.last_seen_at}
                     for a in aliases_to_remove],
                    ensure_ascii=False,
                ))
            else:
                print(f"（dry-run）將刪除 {len(aliases_to_remove)} 筆別名：", file=sys.stderr)
                for a in aliases_to_remove:
                    print(f"  term_id={a.term_id}  alias={a.alias_text!r}  last_seen={a.last_seen_at}",
                          file=sys.stderr)
            return 0
        else:
            count = repo.revoke_aliases(created_by=created_by, since=since_dt, source=source)
    finally:
        repo.close()

    result: dict[str, Any] = {"deleted": count, "created_by": created_by, "source": source}
    if since_dt:
        result["since"] = args.since
    if use_json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"已刪除 {count} 筆由 {created_by!r} 建立的 {source!r} 別名。", file=sys.stderr)
    return 0


def _list_revocable_aliases(
    repo: Any,
    *,
    created_by: str,
    since: "datetime | None",
    source: str,
) -> list[Any]:
    """列出符合 revoke 條件的別名（dry-run 輔助）。"""
    from datetime import datetime

    # 掃描所有詞條的別名
    result = []
    all_terms = repo.list_terms()
    for term in all_terms:
        for alias in repo.list_aliases(term.id):
            if alias.created_by != created_by or alias.source != source:
                continue
            if since is not None:
                # last_seen_at 可能是字串（SQLite）或 datetime（PG）
                last_seen = alias.last_seen_at
                if isinstance(last_seen, str):
                    try:
                        last_seen = datetime.fromisoformat(last_seen)
                    except ValueError:
                        continue
                if last_seen < since:
                    continue
            result.append(alias)
    return result


# ── 子指令：verify-alias ──────────────────────────────────────────────────


def _cmd_verify_alias(args: Namespace, use_json: bool) -> int:
    """將別名 is_verified 設為 1（人工確認）。"""
    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2

    unverify: bool = args.subcmd == "unverify-alias"
    alias_text: str = args.alias
    term_filter: str | None = getattr(args, "term", None)
    domain_tag: str = args.domain

    repo = open_glossary_repo(url)
    try:
        # 搜尋包含此別名的所有詞條
        all_terms = repo.list_terms(
            domain_tag=domain_tag if domain_tag != "general" else None,
        )
        matched_terms = []
        for term in all_terms:
            alias_obj = repo.get_alias(term.id, alias_text)
            if alias_obj is not None:
                matched_terms.append(term)

        if not matched_terms:
            _err(f"找不到別名：{alias_text!r}（領域：{domain_tag}）")
            return 2

        if len(matched_terms) > 1 and not term_filter:
            _err(
                f"別名 {alias_text!r} 對應多個詞條，請用 --term 指定標準詞：\n"
                + "\n".join(f"  [{t.id}] {t.canonical_term}" for t in matched_terms)
            )
            return 2

        # 以 --term 消歧義
        if term_filter:
            target_terms = [t for t in matched_terms if t.canonical_term == term_filter]
            if not target_terms:
                _err(
                    f"別名 {alias_text!r} 在詞條 {term_filter!r} 下找不到"
                )
                return 2
            term = target_terms[0]
        else:
            term = matched_terms[0]

        try:
            if unverify:
                repo.unverify_alias(term.id, alias_text)
            else:
                repo.verify_alias(term.id, alias_text)
        except ValueError as exc:
            _err(str(exc))
            return 2

    finally:
        repo.close()

    output: dict[str, Any] = {
        "action": "unverify_alias" if unverify else "verify_alias",
        "term_id": term.id,
        "canonical_term": term.canonical_term,
        "alias_text": alias_text,
        "is_verified": 0 if unverify else 1,
    }
    if use_json:
        print(json.dumps(output, ensure_ascii=False))
    else:
        print(
            f"{'已取消驗證' if unverify else '已驗證'}別名 {alias_text!r} → [{term.id}] {term.canonical_term}",
            file=sys.stderr,
        )
    return 0


# ── 子指令：promote ────────────────────────────────────────────────────────


def _cmd_promote(args: Namespace, use_json: bool) -> int:
    """將候選詞條狀態從 candidate 升格為 active。"""
    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2

    canonical_term: str = args.term_name
    domain_tag: str = args.domain
    language: str = args.language

    repo = open_glossary_repo(url)
    try:
        term = repo.get_term_by_canonical(canonical_term, domain_tag, language)
        if term is None:
            _err(f"找不到詞條：{canonical_term!r}（領域：{domain_tag}，語言：{language}）")
            return 2

        if term.status == "active":
            msg = f"詞條 {canonical_term!r} 已是 active 狀態，無需 promote。"
            if use_json:
                print(json.dumps({
                    "action": "promote",
                    "canonical_term": canonical_term,
                    "new_status": "active",
                    "noop": True,
                }, ensure_ascii=False))
            else:
                print(msg, file=sys.stderr)
            return 0

        try:
            repo.set_term_status(term.id, "active")
        except ValueError as exc:
            _err(str(exc))
            return 2

    finally:
        repo.close()

    output: dict[str, Any] = {
        "action": "promote",
        "term_id": term.id,
        "canonical_term": canonical_term,
        "previous_status": term.status,
        "new_status": "active",
    }
    if use_json:
        print(json.dumps(output, ensure_ascii=False))
    else:
        print(
            f"已升格詞條 [{term.id}] {canonical_term!r}：{term.status} → active",
            file=sys.stderr,
        )
    return 0


# ── 子指令：apply-review（ticket 22）──────────────────────────────────


def _cmd_apply_review(args: Namespace, use_json: bool) -> int:
    """套用審查檔中勾選的別名：設為已驗證；右側詞條被改寫時改掛到該詞條。"""
    from pipeline.glossary.repo import open_glossary_repo
    from pipeline.glossary.review import parse_review

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2
    try:
        text = Path(args.review_file).read_text(encoding="utf-8")
    except OSError as exc:
        _err(f"審查檔讀取失敗：{exc}")
        return 2

    picked = parse_review(text)
    verified: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    repo = open_glossary_repo(url)
    try:
        for alias_text, canonical in picked:
            term = repo.get_term_by_canonical(canonical, args.domain, args.language)
            if term is None:
                skipped.append({
                    "alias": alias_text, "term": canonical,
                    "reason": f"詞條不存在，請先 meeting glossary add {canonical}",
                })
                continue
            if repo.get_alias(term.id, alias_text) is not None:
                repo.verify_alias(term.id, alias_text)
            else:
                repo.upsert_alias(
                    term.id, alias_text, "manual", is_verified=1,
                    created_by=getattr(args, "user", None) or "system",
                )
            # 改掛：同領域其他詞條下同字的未驗證別名一併移除，否則會一直出現在待審清單
            for other in repo.list_terms(domain_tag=args.domain, language=args.language):
                if other.id == term.id:
                    continue
                stale = repo.get_alias(other.id, alias_text)
                if stale is not None and not stale.is_verified:
                    repo.delete_alias(stale.id)
            verified.append({"alias": alias_text, "term": canonical})
    finally:
        repo.close()

    if use_json:
        print(json.dumps({"verified": verified, "skipped": skipped}, ensure_ascii=False))
    else:
        print(f"已驗證 {len(verified)} 筆，略過 {len(skipped)} 筆", file=sys.stderr)
        for v in verified:
            print(f"  ✓ {v['alias']} → {v['term']}", file=sys.stderr)
        for k in skipped:
            print(f"  ✗ {k['alias']} → {k['term']}：{k['reason']}", file=sys.stderr)
    return 1 if skipped else 0


# ── 子指令：list --pending（新增至 _cmd_list）─────────────────────────────


def _cmd_list_pending(args: Namespace, use_json: bool) -> int:
    """列出 candidate 詞條與 is_verified=0 的別名（含 source、occurrence_count）。"""
    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2

    domain_filter: str | None = args.domain if args.domain != "general" else None

    repo = open_glossary_repo(url)
    try:
        # 1. candidate 詞條
        pending_terms = repo.list_terms(domain_tag=domain_filter, status="candidate")

        # 2. is_verified=0 別名（來自所有狀態的詞條）
        all_terms = repo.list_terms(domain_tag=domain_filter)
        pending_aliases_rows = []
        for term in all_terms:
            for alias in repo.list_aliases(term.id):
                if alias.is_verified == 0:
                    pending_aliases_rows.append((term, alias))

    finally:
        repo.close()

    if use_json:
        output: dict[str, Any] = {
            "pending_terms": [
                {
                    "id": t.id,
                    "canonical_term": t.canonical_term,
                    "domain_tag": t.domain_tag,
                    "language": t.language,
                    "status": t.status,
                    "hit_count": t.hit_count,
                }
                for t in pending_terms
            ],
            "pending_aliases": [
                {
                    "id": a.id,
                    "term_id": a.term_id,
                    "canonical_term": t.canonical_term,
                    "alias_text": a.alias_text,
                    "source": a.source,
                    "occurrence_count": a.occurrence_count,
                    "confidence_score": a.confidence_score,
                    "is_verified": a.is_verified,
                }
                for t, a in pending_aliases_rows
            ],
            "total_pending_terms": len(pending_terms),
            "total_pending_aliases": len(pending_aliases_rows),
        }
        print(json.dumps(output, ensure_ascii=False))
    else:
        if pending_terms:
            print("── 候選詞條（candidate）──")
            for t in pending_terms:
                print(f"  [{t.id}] {t.canonical_term}  ({t.domain_tag}/{t.language})")
        if pending_aliases_rows:
            print("── 待驗證別名（is_verified=0）──")
            for t, a in pending_aliases_rows:
                print(
                    f"  [{a.id}] {a.alias_text!r} → {t.canonical_term}"
                    f"  source={a.source}  出現:{a.occurrence_count}"
                )
        if not pending_terms and not pending_aliases_rows:
            print("（無待確認項目）")

    return 0


# ── 子指令：stats ──────────────────────────────────────────────────────────


def _cmd_stats(args: Namespace, use_json: bool) -> int:
    from pipeline.glossary.repo import open_glossary_repo

    url = _resolve_url(args)
    if not url:
        _err("未指定資料庫 URL")
        return 2

    repo = open_glossary_repo(url)
    try:
        s = repo.stats(domain_tag=args.domain if args.domain != "general" else None)
    finally:
        repo.close()

    output: dict[str, Any] = {
        "total_terms": s.total_terms,
        "active_terms": s.active_terms,
        "candidate_terms": s.candidate_terms,
        "total_aliases": s.total_aliases,
        "verified_aliases": s.verified_aliases,
        "domains": s.domains,
    }
    if use_json:
        print(json.dumps(output, ensure_ascii=False))
    else:
        print(f"詞條總數：{s.total_terms}（啟用 {s.active_terms}，候選 {s.candidate_terms}）")
        print(f"別名總數：{s.total_aliases}（已驗證 {s.verified_aliases}）")
        print(f"領域：{', '.join(s.domains) or '（無）'}")
    return 0


# ── 主函式 ────────────────────────────────────────────────────────────────


def _err(msg: str) -> None:
    print(f"錯誤：{msg}", file=sys.stderr)


def build_parser() -> ArgumentParser:
    """建立 argparse 解析器（供測試與 __main__ 共用）。"""
    parser = ArgumentParser(
        prog="python -m pipeline.glossary",
        description="詞庫管理工具",
    )
    parser.add_argument("--url", metavar="URL", help="資料庫 URL")
    parser.add_argument("--user", default="system", metavar="USER", help="建立者帳號")
    parser.add_argument(
        "--json", dest="use_json", action="store_true", help="輸出 JSON 至 stdout"
    )
    parser.add_argument("--domain", default="general", metavar="TAG", help="領域標籤")
    parser.add_argument("--language", default="zh", metavar="LANG", help="語言代碼")

    sub = parser.add_subparsers(dest="subcmd", metavar="子指令")
    sub.required = True

    # import
    p_import = sub.add_parser("import", help="從 CSV 匯入種子詞庫")
    p_import.add_argument("csv_file", metavar="CSV", help="CSV 檔案路徑")

    # list
    p_list = sub.add_parser("list", help="列出詞條")
    p_list.add_argument("--status", metavar="STATUS", help="篩選狀態（active/candidate/deprecated）")
    p_list.add_argument(
        "--pending", action="store_true",
        help="只列 candidate 詞條與 is_verified=0 的別名（待確認項目）",
    )

    # add
    p_add = sub.add_parser("add", help="新增單一詞條")
    p_add.add_argument("--term", required=True, metavar="TERM", help="標準詞")
    p_add.add_argument("--description", default="", metavar="DESC", help="語意說明")

    # stats
    sub.add_parser("stats", help="顯示統計資訊")

    # export-prompts
    p_export = sub.add_parser("export-prompts", help="編譯並輸出 asr_prompts.json")
    p_export.add_argument("-o", "--output", metavar="FILE", help="輸出檔案路徑（不指定則印至 stdout）")
    p_export.add_argument("--limit", type=int, default=30, metavar="N", help="最多取幾個詞條（預設 30）")

    # verify-alias
    p_verify = sub.add_parser("verify-alias", help="人工確認別名（is_verified → 1）")
    p_verify.add_argument("alias", metavar="ALIAS", help="別名文字")
    p_verify.add_argument(
        "--term", metavar="TERM", dest="term",
        help="標準詞（同一別名對應多個詞條時用於消歧義）",
    )

    # apply-review
    p_apply = sub.add_parser("apply-review", help="套用待審別名審查檔中勾選的項目")
    p_apply.add_argument("review_file", metavar="FILE", help="meeting learn --reference 產生的 *_alias_review.md")

    # unverify-alias
    p_unverify = sub.add_parser("unverify-alias", help="取消別名驗證（is_verified → 0，規則替換不再使用）")
    p_unverify.add_argument("alias", metavar="ALIAS", help="別名文字")
    p_unverify.add_argument(
        "--term", metavar="TERM", dest="term",
        help="標準詞（同一別名對應多個詞條時用於消歧義）",
    )

    # promote
    p_promote = sub.add_parser("promote", help="將候選詞條（candidate）升格為 active")
    p_promote.add_argument("term_name", metavar="TERM", help="標準詞")

    # revoke
    p_revoke = sub.add_parser("revoke", help="撤回自動回寫的別名（軌道 A）")
    p_revoke.add_argument("--by", dest="user", required=True, metavar="USER", help="建立者帳號")
    p_revoke.add_argument("--since", metavar="YYYY-MM-DD", help="只撤回此日期之後建立的別名")
    p_revoke.add_argument(
        "--source", default="llm_auto", metavar="SRC",
        help="別名來源（預設 llm_auto）"
    )
    p_revoke.add_argument(
        "--dry-run", action="store_true",
        help="試跑：列出將被刪除的別名，不真正刪除"
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI 主函式，回傳結束碼。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    use_json: bool = args.use_json

    dispatch = {
        "import": _cmd_import,
        "list": _cmd_list,
        "add": _cmd_add,
        "stats": _cmd_stats,
        "export-prompts": _cmd_export_prompts,
        "revoke": _cmd_revoke,
        "verify-alias": _cmd_verify_alias,
        "unverify-alias": _cmd_verify_alias,
        "promote": _cmd_promote,
        "apply-review": _cmd_apply_review,
    }

    handler = dispatch.get(args.subcmd)
    if handler is None:
        _err(f"未知子指令：{args.subcmd}")
        return 2

    try:
        return handler(args, use_json)
    except KeyboardInterrupt:
        _err("使用者中斷")
        return 1
    except Exception as exc:  # noqa: BLE001
        _err(f"執行期錯誤：{exc}")
        if os.environ.get("MEETING_DEBUG"):
            import traceback
            traceback.print_exc(file=sys.stderr)
        return 1
