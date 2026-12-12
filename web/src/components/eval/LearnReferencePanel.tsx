import { ArrowRight, Sparkles } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Spinner } from '../ui/Spinner';

type LearnResult = Schemas['JobLearnReferenceResponse'];

export interface LearnReferencePanelProps {
  termsOnly: boolean;
  onTermsOnlyChange: (checked: boolean) => void;
  onRunLearn: () => void;
  isPending: boolean;
  canSubmit: boolean;
  result: LearnResult | null;
}

export function LearnReferencePanel({
  termsOnly,
  onTermsOnlyChange,
  onRunLearn,
  isPending,
  canSubmit,
  result,
}: LearnReferencePanelProps) {
  return (
    <section
      aria-label="從參考稿學習別名"
      className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
    >
      <div className="flex items-center justify-between gap-4 flex-wrap">
        <div className="flex flex-col gap-0.5">
          <h2 className="text-ui-md font-semibold text-text-main">從正確稿學習</h2>
          <p className="text-ui-xs text-text-muted">
            比對正確稿與 ASR 原文，自動萃取誤聽別名並寫入詞庫（寫入操作）
          </p>
        </div>

        <div className="flex items-center gap-3 shrink-0">
          <label className="inline-flex items-center gap-2 text-ui-sm text-text-main cursor-pointer select-none">
            <input
              type="checkbox"
              checked={termsOnly}
              onChange={(e) => onTermsOnlyChange(e.target.checked)}
              className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4"
            />
            <span className="font-mono text-ui-xs">terms_only</span>
            <span className="text-ui-xs text-text-muted">僅限音韻相近詞</span>
          </label>

          <Button
            variant="primary"
            size="md"
            disabled={!canSubmit || isPending}
            aria-busy={isPending}
            onClick={onRunLearn}
          >
            {isPending ? (
              <Spinner label="學習中…" className="text-on-primary" />
            ) : (
              <>
                <Sparkles className="w-3.5 h-3.5" aria-hidden="true" />
                <span>從參考稿學習別名</span>
              </>
            )}
          </Button>
        </div>
      </div>

      {result ? (
        <div className="flex flex-col gap-3.5 pt-3 border-t border-border">
          {/* 4 類統計摘要 */}
          <div className="grid grid-cols-4 gap-3 tabular-nums" aria-label="學習結果統計">
            <div className="rounded-md bg-success-soft/50 border border-success/30 px-3 py-2 flex items-center justify-between">
              <span className="text-ui-xs text-success">新增</span>
              <span className="font-mono text-ui-title text-success">
                {result.added_aliases.length}
              </span>
            </div>
            <div className="rounded-md bg-primary-soft/60 border border-primary/30 px-3 py-2 flex items-center justify-between">
              <span className="text-ui-xs text-primary-accent">自動升格</span>
              <span className="font-mono text-ui-title text-primary-accent">
                {result.promoted.length}
              </span>
            </div>
            <div className="rounded-md bg-amber-bg/60 border border-amber-line/40 px-3 py-2 flex items-center justify-between">
              <span className="text-ui-xs text-amber-text">待人工確認</span>
              <span className="font-mono text-ui-title text-amber-text">
                {result.pending.length}
              </span>
            </div>
            <div className="rounded-md bg-surface-elevated border border-border px-3 py-2 flex items-center justify-between">
              <span className="text-ui-xs text-text-muted">略過</span>
              <span className="font-mono text-ui-title text-text-muted">
                {result.skipped.length}
              </span>
            </div>
          </div>

          {result.new_terms.length > 0 ? (
            <div className="flex items-center gap-2 flex-wrap text-ui-xs">
              <span className="text-text-muted">新標準詞：</span>
              {result.new_terms.map((term) => (
                <Badge key={term} tone="success" className="font-mono">
                  {term}
                </Badge>
              ))}
            </div>
          ) : null}

          {/* 4 類明細清單 */}
          <div className="grid grid-cols-2 gap-3">
            {/* 新增別名 */}
            <div className="rounded-md bg-canvas border border-border overflow-hidden">
              <div className="px-3 py-2 border-b border-border flex items-center justify-between">
                <span className="text-ui-xs font-semibold text-text-main">新增別名</span>
                <Badge tone="success" className="font-mono tabular-nums">
                  {result.added_aliases.length}
                </Badge>
              </div>
              {result.added_aliases.length === 0 ? (
                <p className="px-3 py-3 text-ui-xs text-text-muted">無新增別名</p>
              ) : (
                <ul className="divide-y divide-border text-ui-xs max-h-48 overflow-y-auto">
                  {result.added_aliases.map((item, idx) => (
                    <li
                      key={`${item.term_id}-${item.alias_text}-${idx}`}
                      className="px-3 py-2 flex items-center justify-between gap-2"
                    >
                      <span className="font-mono text-text-main">
                        {item.alias_text} → {item.canonical_term}
                      </span>
                      <div className="flex items-center gap-1 shrink-0">
                        {item.is_new_term ? <Badge tone="success">新標準詞</Badge> : null}
                        <Badge tone="neutral" className="font-mono">
                          {item.action}
                        </Badge>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* 自動升格 */}
            <div className="rounded-md bg-canvas border border-border overflow-hidden">
              <div className="px-3 py-2 border-b border-border flex items-center justify-between">
                <span className="text-ui-xs font-semibold text-text-main">自動升格別名</span>
                <Badge tone="primary" className="font-mono tabular-nums">
                  {result.promoted.length}
                </Badge>
              </div>
              {result.promoted.length === 0 ? (
                <p className="px-3 py-3 text-ui-xs text-text-muted">無自動升格項目</p>
              ) : (
                <ul className="divide-y divide-border text-ui-xs max-h-48 overflow-y-auto">
                  {result.promoted.map((item, idx) => (
                    <li
                      key={`${item.alias_text}-${item.canonical_term}-${idx}`}
                      className="px-3 py-2 flex items-center justify-between gap-2"
                    >
                      <span className="font-mono text-primary-accent">
                        {item.alias_text} → {item.canonical_term}
                      </span>
                      <Badge tone="primary">已驗證</Badge>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* 待人工確認 */}
            <div className="rounded-md bg-canvas border border-border overflow-hidden">
              <div className="px-3 py-2 border-b border-border flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-ui-xs font-semibold text-text-main">待人工確認</span>
                  <Badge tone="warning" className="font-mono tabular-nums">
                    {result.pending.length}
                  </Badge>
                </div>
                <Link
                  to="/studio/glossary?tab=pending"
                  className="inline-flex items-center gap-1 text-ui-xs text-primary-accent hover:underline shrink-0"
                >
                  <span>前往詞庫待審分頁</span>
                  <ArrowRight className="w-3 h-3" aria-hidden="true" />
                </Link>
              </div>
              {result.pending.length === 0 ? (
                <p className="px-3 py-3 text-ui-xs text-text-muted">無待人工確認項目</p>
              ) : (
                <ul className="divide-y divide-border text-ui-xs max-h-48 overflow-y-auto">
                  {result.pending.map((item, idx) => (
                    <li
                      key={`${item.alias_text}-${item.canonical_term}-${idx}`}
                      className="px-3 py-2 flex flex-col gap-0.5"
                    >
                      <span className="font-mono text-amber-text">
                        {item.alias_text} → {item.canonical_term}
                      </span>
                      <span className="text-text-muted">{item.reason}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* 略過項目 */}
            <div className="rounded-md bg-canvas border border-border overflow-hidden">
              <div className="px-3 py-2 border-b border-border flex items-center justify-between">
                <span className="text-ui-xs font-semibold text-text-main">略過項目</span>
                <Badge tone="neutral" className="font-mono tabular-nums">
                  {result.skipped.length}
                </Badge>
              </div>
              {result.skipped.length === 0 ? (
                <p className="px-3 py-3 text-ui-xs text-text-muted">無略過項目</p>
              ) : (
                <ul className="divide-y divide-border text-ui-xs max-h-48 overflow-y-auto">
                  {result.skipped.map((item, idx) => (
                    <li
                      key={`${item.wrong_span}-${item.corrected_span}-${idx}`}
                      className="px-3 py-2 flex flex-col gap-0.5"
                    >
                      <span className="font-mono text-text-main">
                        {item.wrong_span} → {item.corrected_span}
                      </span>
                      <span className="text-text-muted">{item.reason}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
