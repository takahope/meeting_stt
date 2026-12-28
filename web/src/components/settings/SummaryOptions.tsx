import type { Schemas } from '../../api/client';
import { qwenSummaryLabel } from './llmHelpers';

const base = { temperature: 0.3, top_p: 0.85, top_k: 15, min_p: 0.02 };
const low = { temperature: 0.1, top_p: 0.8, top_k: 10, min_p: 0.03 };
export type Options = {
  method?: 'standard' | 'checked';
  low_temperature?: boolean;
  sampling?: Partial<typeof base>;
};
type Layer = { summary_llm?: unknown; summary_options?: unknown; llm?: unknown };
export function modelSpec(spec?: string | null) {
  return qwenSummaryLabel(spec) ? 'profile:qwen4' : spec ?? '';
}
export function optionsFor(...layers: (Layer | undefined)[]): Options {
  const options: Options = {};
  for (const layer of layers) {
    const spec = layer?.summary_llm || layer?.llm;
    if (typeof spec === 'string' && qwenSummaryLabel(spec)) {
      Object.assign(options, { method: 'checked', low_temperature: spec === 'qwen4-calibrated', sampling: {} });
    }
    Object.assign(options, layer?.summary_options);
  }
  return options;
}

type Props = {
  model?: string | null;
  providers: Schemas['ProviderOut'][];
  value: Options;
  inherited?: Options;
  onChange: (value: Options) => void;
  disabled?: boolean;
  loading?: boolean;
};

export function SummaryOptions({ model, providers, value, inherited, onChange, disabled, loading }: Props) {
  if (loading) return <p className="text-ui-xs text-text-muted">正在讀取整理方法與取樣設定…</p>;
  const effective = { ...inherited, ...value };
  const checked = effective.method === 'checked';
  const cold = effective.low_temperature ?? false;
  const provider = providers.find(p => 'profile:' + p.name === modelSpec(model));
  const local = provider?.effective_locality === 'local';
  const llama = model?.startsWith('local:') || (local && provider?.kind === 'llama-server');
  const canCheck = llama || (local && provider?.supports_summary_json);
  const canSample = llama || (local && provider?.supports_sampling);
  const custom = Boolean(Object.keys(effective.sampling ?? {}).length);
  const values = custom ? effective.sampling! : cold ? low : checked ? base : {
    temperature: provider?.temperature ?? 1, top_p: provider?.top_p ?? 0.95,
    top_k: provider?.top_k ?? 20, min_p: provider?.min_p ?? 0,
  };
  function update(key: keyof Options, next: Options[keyof Options]) {
    const result = { ...value, [key]: next };
    if (next === undefined) delete result[key];
    onChange(result);
  }
  const invalid = (checked && !canCheck) || ((cold || custom) && !canSample);
  return (
    <fieldset disabled={disabled} className="min-w-0 space-y-2 rounded-md border border-border p-3 text-ui-xs text-text-main disabled:opacity-60">
      <label className="flex flex-wrap items-center justify-between gap-2">
        整理方法
        <select aria-label="整理方法" className="h-8 rounded-md border border-border bg-canvas px-2"
          value={value.method ?? (inherited ? '' : 'standard')}
          onChange={e => update('method', (e.target.value || undefined) as Options['method'])}>
          {inherited && <option value="">沿用預設（{inherited.method === 'checked' ? '分段複核' : '標準整理'}）</option>}
          <option value="standard">標準整理</option>
          <option value="checked" disabled={!canCheck}>分段複核</option>
        </select>
      </label>
      <div className="flex items-center justify-between gap-2">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={cold} disabled={!canSample && !cold}
            onChange={e => update('low_temperature', e.target.checked)} />低溫取樣
        </label>
        {inherited && (value.low_temperature === undefined ? <span>沿用預設</span> :
          <button type="button" className="text-primary" onClick={() => update('low_temperature', undefined)}>沿用預設低溫設定</button>)}
      </div>
      <p className="text-text-muted">{checked ? '分段擷取、語意複核，最多評審三輪。低溫和自訂參數只用於語意複核。' : '一次整理整份逐字稿。低溫和自訂參數套用於整份總結。'}</p>
      {!canCheck && <p className="text-text-muted">分段複核需要支援 JSON Schema 的本機模型。</p>}
      {!canSample && <p className="text-text-muted">低溫與自訂參數需要支援四項取樣參數的本機模型。</p>}
      {invalid && <p role="alert" className="text-danger">目前組合無法執行。請改選模型，或調整上方方法與取樣設定。</p>}
      {(canSample || custom) && <details>
        <summary className="cursor-pointer text-primary">進階參數設定{custom ? '（自訂值優先）' : ''}</summary>
        <div className="my-2 grid grid-cols-2 gap-2">
          {(Object.keys(base) as (keyof typeof base)[]).map(key => (
            <label key={key}>{key}
              <input type="number" className="mt-1 w-full rounded border border-border bg-canvas p-1"
                min={0} max={key.endsWith('_p') ? 1 : undefined} step={key === 'top_k' ? 1 : 'any'}
                required disabled={!canSample} value={values[key] ?? ''}
                onChange={e => update('sampling', { ...values, [key]: e.target.value === '' ? undefined : e.target.valueAsNumber })} />
            </label>
          ))}
        </div>
        {!llama && !cold && !custom && <p>端點使用伺服器預設值，編輯後才會送出四項參數。</p>}
        <button type="button" className="text-primary" onClick={() => update('sampling', {})}>恢復預設值</button>
        {inherited && value.sampling && <button type="button" className="ml-3 text-primary" onClick={() => update('sampling', undefined)}>沿用上層參數</button>}
      </details>}
    </fieldset>
  );
}
