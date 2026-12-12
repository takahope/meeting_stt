import { useId } from 'react';
import type { Schemas } from '../../api/client';
import { LocalityBadge } from './LocalityBadge';
import { BUILTIN_CLOUD_SPECS, resolveSpecLocality } from './llmHelpers';

interface LlmSpecSelectProps {
  id?: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  providers: Schemas['ProviderOut'][];
  privacy: string | null | undefined;
  emptyOptionLabel?: string;
  includeBuiltins?: boolean;
  disabled?: boolean;
  hint?: string;
  /** When value is empty, use this spec to derive the locality badge */
  effectiveValue?: string;
}

export function LlmSpecSelect({
  id,
  label,
  value,
  onChange,
  providers,
  privacy,
  emptyOptionLabel = '（未指定／沿用預設）',
  includeBuiltins = true,
  disabled = false,
  hint,
  effectiveValue,
}: LlmSpecSelectProps) {
  const autoId = useId();
  const selectId = id ?? autoId;
  const isLocalOnly = privacy === 'local-only';
  const badgeSpec = value || effectiveValue || '';
  const selectedLocality = resolveSpecLocality(badgeSpec, providers);
  const selectedIsBlockedCloud = isLocalOnly && resolveSpecLocality(value, providers) === 'cloud';

  const knownValues = new Set<string>([
    '',
    ...providers.map((p) => `profile:${p.name}`),
    ...(includeBuiltins ? BUILTIN_CLOUD_SPECS.map((b) => b.value) : []),
  ]);
  const hasCustomCurrent = Boolean(value) && !knownValues.has(value);
  const customLocality = hasCustomCurrent ? resolveSpecLocality(value, providers) : null;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2 min-h-5">
        <label htmlFor={selectId} className="text-ui-xs font-medium text-text-muted">
          {label}
        </label>
        {selectedLocality ? (
          <LocalityBadge locality={selectedLocality} locked={selectedIsBlockedCloud} />
        ) : null}
      </div>
      <select
        id={selectId}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30 disabled:opacity-60"
      >
        <option value="">{emptyOptionLabel}</option>
        {providers.map((p) => {
          const isCloud = p.effective_locality !== 'local';
          const optDisabled = isLocalOnly && isCloud;
          const locLabel = isCloud ? '雲端' : '本機';
          const detail = p.kind === 'llama-server' ? 'llama-server' : p.model;
          return (
            <option key={p.name} value={`profile:${p.name}`} disabled={optDisabled}>
              {`[${locLabel}] ${p.name} (${detail})${optDisabled ? ' — 僅限本機不可選' : ''}`}
            </option>
          );
        })}
        {includeBuiltins
          ? BUILTIN_CLOUD_SPECS.map((spec) => (
              <option key={spec.value} value={spec.value} disabled={isLocalOnly}>
                {`[雲端] ${spec.label}${isLocalOnly ? ' — 僅限本機不可選' : ''}`}
              </option>
            ))
          : null}
        {hasCustomCurrent ? (
          <option
            value={value}
            disabled={isLocalOnly && customLocality === 'cloud'}
          >
            {`[${customLocality === 'local' ? '本機' : customLocality === 'cloud' ? '雲端' : '自訂'}] ${value}`}
          </option>
        ) : null}
      </select>
      {selectedIsBlockedCloud ? (
        <p className="text-ui-xs text-danger">
          目前為「僅限本機」隱私模式，不可使用雲端模型，請改選本機設定檔後再儲存。
        </p>
      ) : hint ? (
        <p className="text-ui-xs text-text-muted">{hint}</p>
      ) : null}
    </div>
  );
}
