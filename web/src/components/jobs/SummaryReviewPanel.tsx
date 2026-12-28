import type { Schemas } from '../../api/client';
import { qwenSummaryLabel } from '../settings/llmHelpers';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';

const flags: Record<string, string> = {
  'RL-01': '事實或歸屬錯誤',
  'RL-02': '決議狀態需覆核',
  'RL-03': '關鍵異議遺漏',
  'RL-04': '未解矛盾遺漏',
  'RL-05': '待辦依據不足',
};

type Props = {
  settings?: Schemas['JobOut']['summary_settings'];
  review: Schemas['JobOut']['summary_review'];
  busy: boolean;
  onDownload: () => void;
};

function samplingText(value: unknown) {
  if (!value || typeof value !== 'object') return '服務預設';
  return Object.entries(value).map(([key, item]) => key + ' ' + item).join(' · ');
}

export function SummaryReviewPanel({settings, ...props}: Props) {
  return <>
    {settings && <section className="mb-3 space-y-1 rounded-md border border-border p-3 text-ui-xs">
      <h3 className="font-semibold">此版總結設定</h3>
      <p>{[settings.profile, settings.model].filter(Boolean).join(' ／ ')} · {settings.method === 'checked' ? '分段複核' : '標準整理'} · 低溫取樣{settings.low_temperature ? '開啟' : '關閉'}</p>
      <p>一般生成　{samplingText(settings.base)}</p>
      {settings.method === 'checked' && <p>語意複核　{samplingText(settings.assessment)}</p>}
    </section>}
    <Review {...props} />
  </>;
}

function Review({review, busy, onDownload}: Props) {
  const selected = review?.rounds[review.selected - 1];
  if (!review || !selected) {
    return <p className="mb-4 text-ui-xs text-text-muted">此版總結無評審紀錄</p>;
  }
  const label = qwenSummaryLabel(review.provider_spec) ?? review.provider_spec;
  return (
    <section aria-label="總結評審" className="mb-5 rounded-lg border border-border bg-surface p-4 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-ui-md font-semibold text-text-main">總結評審</h3>
        <Badge tone={selected.passed ? 'success' : 'warning'} dot>
          {selected.passed ? '驗收通過' : '未通過，需覆核'}
        </Badge>
        {label && <span className="ml-auto text-ui-xs text-text-muted">{label}</span>}
      </div>
      <ol className="flex flex-wrap gap-2">
        {review.rounds.map((round, index) => {
          const chosen = index + 1 === review.selected;
          return (
            <li key={index} className={`flex-1 min-w-32 rounded-md border p-3 ${chosen ? 'border-primary bg-primary-soft' : 'border-border bg-canvas'}`}>
              <div className="flex flex-wrap items-center gap-2 text-ui-xs text-text-muted">
                第 {index + 1} 輪 {chosen && <Badge tone="primary">採用</Badge>}
              </div>
              <div className="mt-1 text-ui-title font-semibold tabular-nums text-text-main">{round.score} 分</div>
              {round.codes.map(code => (
                <p key={code} className="text-ui-xs text-danger">{code} {flags[code]}</p>
              ))}
              {round.issues > 0 && <p className="text-ui-xs text-amber-text">來源檢查 {round.issues} 項待覆核</p>}
            </li>
          );
        })}
      </ol>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-ui-xs text-text-muted">評審紀錄含逐字稿原文，請妥善保管。</span>
        <Button size="sm" variant="secondary" disabled={busy} onClick={onDownload}>下載評審紀錄 JSON</Button>
      </div>
    </section>
  );
}
