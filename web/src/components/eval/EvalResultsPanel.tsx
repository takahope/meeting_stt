import { useMemo, useState } from 'react';
import type { Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { EmptyState } from '../ui/EmptyState';
import { Spinner } from '../ui/Spinner';

type EvalResult = Schemas['JobEvalResponse'];
type EvalStage = Schemas['EvalStageOut'];

function formatPercent(ratio: number): string {
  return `${(ratio * 100).toFixed(1)}%`;
}

function formatStageLabel(stage: string): { title: string; badgeTone: 'neutral' | 'primary' | 'warning' | 'success' } {
  if (stage === 'llm') {
    return { title: '融合後（LLM 校正）', badgeTone: 'primary' };
  }
  if (stage.startsWith('raw:')) {
    return { title: `${stage.slice(4)}（原始 ASR）`, badgeTone: 'neutral' };
  }
  if (stage.startsWith('rule:')) {
    return { title: `${stage.slice(5)}（規則校正）`, badgeTone: 'warning' };
  }
  return { title: stage, badgeTone: 'neutral' };
}

function cerToneClass(cer: number): { text: string; bar: string } {
  if (cer <= 0.03) {
    return { text: 'text-success', bar: 'bg-success' };
  }
  if (cer <= 0.08) {
    return { text: 'text-amber-text', bar: 'bg-amber-line' };
  }
  return { text: 'text-danger', bar: 'bg-danger' };
}

function hitRateBarClass(stage: string, rate: number): string {
  if (stage === 'llm') return 'bg-primary-accent';
  if (rate >= 0.9) return 'bg-success';
  if (rate >= 0.8) return 'bg-primary-accent';
  return 'bg-text-muted';
}

export interface EvalResultsPanelProps {
  result: EvalResult | null;
  isPending: boolean;
}

export function EvalResultsPanel({ result, isPending }: EvalResultsPanelProps) {
  const [selectedStage, setSelectedStage] = useState<string | null>(null);

  const activeStageFilter = useMemo(() => {
    if (!result || !selectedStage) return null;
    return result.stages.some((s) => s.stage === selectedStage) ? selectedStage : null;
  }, [result, selectedStage]);

  const visibleStages: EvalStage[] = useMemo(() => {
    if (!result) return [];
    if (!activeStageFilter) return result.stages;
    return result.stages.filter((s) => s.stage === activeStageFilter);
  }, [result, activeStageFilter]);

  const missedEntries = useMemo(
    () =>
      visibleStages.flatMap((s) =>
        s.missed_terms.map((item) => ({
          stage: s.stage,
          ...item,
        })),
      ),
    [visibleStages],
  );

  const overcorrectionEntries = useMemo(
    () =>
      visibleStages.flatMap((s) =>
        s.rule_overcorrections.map((item) => ({
          stage: s.stage,
          ...item,
        })),
      ),
    [visibleStages],
  );

  if (isPending && !result) {
    return (
      <div className="rounded-md bg-surface border border-border p-8 flex items-center justify-center">
        <Spinner label="正在執行唯讀量測…" />
      </div>
    );
  }

  if (!result) {
    return (
      <EmptyState
        title="尚未執行量測"
        description="在左側貼上或上傳 .txt / .md 正確稿後，點擊「執行唯讀量測」即可查看各階段 CER、詞庫命中率、漏詞與規則過度校正。此操作純唯讀，不會修改詞庫或寫入磁碟。"
      />
    );
  }

  const latestStage = result.stages[result.stages.length - 1] ?? null;
  const totalMissedCount = result.stages.reduce((sum, s) => sum + s.missed_terms.length, 0);
  const totalOvercorrectionCount = result.stages.reduce(
    (sum, s) => sum + s.rule_overcorrections.length,
    0,
  );

  return (
    <div className="flex flex-col gap-4">
      {/* 狀態統計列 */}
      <div className="grid grid-cols-4 gap-3 tabular-nums" aria-label="量測狀態統計">
        <div className="rounded-md bg-surface border border-border px-3.5 py-2.5 flex flex-col gap-0.5">
          <span className="text-ui-xs text-text-muted">正確稿字元數</span>
          <span className="font-mono text-ui-title text-text-main">
            {result.gold_chars.toLocaleString()}
            <span className="text-ui-xs text-text-muted font-ui ml-1">字</span>
          </span>
        </div>
        <div className="rounded-md bg-surface border border-border px-3.5 py-2.5 flex flex-col gap-0.5">
          <span className="text-ui-xs text-text-muted">評測階段 / 最終 CER</span>
          <span className="font-mono text-ui-title text-text-main">
            {latestStage ? formatPercent(latestStage.cer) : '—'}
            <span className="text-ui-xs text-text-muted font-ui ml-1.5">
              （{result.stages.length} 階段）
            </span>
          </span>
        </div>
        <div className="rounded-md bg-surface border border-border px-3.5 py-2.5 flex flex-col gap-0.5">
          <span className="text-ui-xs text-text-muted">最終詞庫命中率</span>
          <span className="font-mono text-ui-title text-primary-accent">
            {latestStage ? formatPercent(latestStage.term_hit_rate) : '—'}
            {latestStage ? (
              <span className="text-ui-xs text-text-muted font-ui ml-1.5">
                {latestStage.term_hits}/{latestStage.term_total}
              </span>
            ) : null}
          </span>
        </div>
        <div className="rounded-md bg-surface border border-border px-3.5 py-2.5 flex flex-col gap-0.5">
          <span className="text-ui-xs text-text-muted">累計漏詞 / 過度校正</span>
          <span className="font-mono text-ui-title text-text-main">
            <span className={totalMissedCount > 0 ? 'text-danger' : 'text-success'}>
              {totalMissedCount}
            </span>
            <span className="text-text-muted mx-1">/</span>
            <span className={totalOvercorrectionCount > 0 ? 'text-amber-text' : 'text-text-muted'}>
              {totalOvercorrectionCount}
            </span>
          </span>
        </div>
      </div>

      {/* 各階段 CER 與詞庫命中率比較表 */}
      <div className="rounded-md bg-surface border border-border overflow-hidden">
        <div className="px-4 py-2.5 border-b border-border flex items-center justify-between gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <h2 className="text-ui-md font-semibold text-text-main">各階段 CER 與詞庫命中率比較</h2>
            {isPending ? <Spinner label="更新中…" /> : null}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {activeStageFilter ? (
              <button
                type="button"
                onClick={() => setSelectedStage(null)}
                className="text-ui-xs text-primary-accent hover:underline"
              >
                顯示全部階段
              </button>
            ) : null}
            <span
              className="text-ui-xs text-text-muted font-mono truncate max-w-[260px]"
              title={result.raw_asr_path}
            >
              {result.raw_asr_path}
            </span>
          </div>
        </div>

        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
              <th className="py-2 px-4 font-medium">階段</th>
              <th className="py-2 px-4 font-medium w-24">CER</th>
              <th className="py-2 px-4 font-medium w-36">CER 分佈</th>
              <th className="py-2 px-4 font-medium w-32">詞庫命中率</th>
              <th className="py-2 px-4 font-medium w-36">命中率分佈</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border text-ui-sm tabular-nums">
            {result.stages.map((s) => {
              const { title, badgeTone } = formatStageLabel(s.stage);
              const cerStyle = cerToneClass(s.cer);
              const isSelected = activeStageFilter === s.stage;
              const cerWidthPct = Math.min(100, Math.max(s.cer > 0 ? 3 : 0, s.cer * 100));
              const hitWidthPct = Math.min(100, Math.max(0, s.term_hit_rate * 100));

              return (
                <tr
                  key={s.stage}
                  onClick={() => setSelectedStage((prev) => (prev === s.stage ? null : s.stage))}
                  className={`cursor-pointer transition-colors ${
                    isSelected
                      ? 'bg-primary-soft/50 border-l-2 border-l-primary-accent'
                      : s.stage === 'llm'
                        ? 'bg-primary-soft/20 hover:bg-surface-hover'
                        : 'hover:bg-surface-hover'
                  }`}
                >
                  <td className="py-2 px-4">
                    <button
                      type="button"
                      aria-pressed={isSelected}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedStage((prev) => (prev === s.stage ? null : s.stage));
                      }}
                      className="text-left inline-flex items-center gap-2 focus-visible:outline-none"
                    >
                      <span className="font-medium text-text-main">{title}</span>
                      <Badge tone={badgeTone} className="font-mono">
                        {s.stage}
                      </Badge>
                    </button>
                  </td>
                  <td className={`py-2 px-4 font-mono font-semibold ${cerStyle.text}`}>
                    {formatPercent(s.cer)}
                  </td>
                  <td className="py-2 px-4">
                    <div
                      className="w-full h-2 bg-canvas rounded-full overflow-hidden border border-border"
                      aria-label={`${s.stage} CER ${formatPercent(s.cer)}`}
                    >
                      <div
                        className={`h-full ${cerStyle.bar}`}
                        style={{ width: `${cerWidthPct}%` }}
                      />
                    </div>
                  </td>
                  <td className="py-2 px-4 font-mono text-text-main">
                    <span>{formatPercent(s.term_hit_rate)}</span>
                    <span className="text-ui-xs text-text-muted ml-1.5">
                      ({s.term_hits}/{s.term_total})
                    </span>
                  </td>
                  <td className="py-2 px-4">
                    <div
                      className="w-full h-2 bg-canvas rounded-full overflow-hidden border border-border"
                      aria-label={`${s.stage} 詞庫命中率 ${formatPercent(s.term_hit_rate)}`}
                    >
                      <div
                        className={`h-full ${hitRateBarClass(s.stage, s.term_hit_rate)}`}
                        style={{ width: `${hitWidthPct}%` }}
                      />
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* 漏詞清單 & 過度校正清單 */}
      <div className="grid grid-cols-2 gap-4">
        <div className="rounded-md bg-surface border border-border overflow-hidden">
          <div className="px-3.5 py-2 border-b border-border flex items-center justify-between gap-2">
            <span className="text-ui-sm font-semibold text-text-main">
              漏詞清單{activeStageFilter ? `（${activeStageFilter}）` : ''}
            </span>
            <Badge tone={missedEntries.length > 0 ? 'danger' : 'success'} className="font-mono tabular-nums">
              {missedEntries.length} 筆
            </Badge>
          </div>
          {missedEntries.length === 0 ? (
            <p className="px-3.5 py-4 text-ui-xs text-text-muted">無漏詞紀錄</p>
          ) : (
            <ul className="divide-y divide-border text-ui-xs max-h-64 overflow-y-auto">
              {missedEntries.map((item, idx) => (
                <li
                  key={`${item.stage}-${item.term}-${idx}`}
                  className="px-3.5 py-2 flex flex-col gap-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-mono text-text-main font-medium truncate">
                        {item.term}
                      </span>
                      {!activeStageFilter ? (
                        <Badge tone="neutral" className="font-mono">
                          {item.stage}
                        </Badge>
                      ) : null}
                    </div>
                    <span className="font-mono text-text-muted tabular-nums shrink-0">
                      命中 {item.found} / 預期 {item.expected}
                    </span>
                  </div>
                  {item.misheard.length > 0 ? (
                    <span className="font-mono text-text-muted">
                      誤聽：{item.misheard.join('、')}
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-md bg-surface border border-border overflow-hidden">
          <div className="px-3.5 py-2 border-b border-border flex items-center justify-between gap-2">
            <span className="text-ui-sm font-semibold text-text-main">
              過度校正清單{activeStageFilter ? `（${activeStageFilter}）` : ''}
            </span>
            <Badge
              tone={overcorrectionEntries.length > 0 ? 'warning' : 'neutral'}
              className="font-mono tabular-nums"
            >
              {overcorrectionEntries.length} 筆
            </Badge>
          </div>
          {overcorrectionEntries.length === 0 ? (
            <p className="px-3.5 py-4 text-ui-xs text-text-muted">無規則過度校正紀錄</p>
          ) : (
            <ul className="divide-y divide-border text-ui-xs max-h-64 overflow-y-auto">
              {overcorrectionEntries.map((item, idx) => (
                <li
                  key={`${item.stage}-${item.alias}-${item.canonical}-${idx}`}
                  className="px-3.5 py-2 flex flex-col gap-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-amber-text font-medium">
                      {item.alias} → {item.canonical}
                    </span>
                    {!activeStageFilter ? (
                      <Badge tone="neutral" className="font-mono shrink-0">
                        {item.stage}
                      </Badge>
                    ) : null}
                  </div>
                  <span className="text-text-muted font-mono">前後文：{item.context}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
