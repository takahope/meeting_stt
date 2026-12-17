import { useQuery } from '@tanstack/react-query';
import { useEffect, useId } from 'react';
import { Link } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import {
  COHERE_LANGUAGE_OPTIONS,
  LANGUAGE_OPTIONS,
  buildAsrEngineOptions,
  cloudEngineSpecs,
  type AsrEngineOption,
} from '../../lib/pipelineOptions';
import { LocalityBadge } from './LocalityBadge';

export function useAsrEngineOptions(additionalSpecs: string[] = [], enabled = true) {
  const query = useQuery({
    queryKey: ['settings', 'asr'],
    enabled,
    queryFn: () => apiRequest<Schemas['SettingsAsrResponse']>('/api/v1/settings/asr'),
  });
  const additionalKey = additionalSpecs.join('\u0000');
  const options = buildAsrEngineOptions(query.data, additionalKey ? additionalKey.split('\u0000') : []);
  return { ...query, options, privacy: query.data?.privacy };
}

interface AsrEngineSelectorProps {
  options: AsrEngineOption[];
  selectedEngines: string[];
  onSelectedEnginesChange: (engines: string[]) => void;
  timingEngine: string;
  onTimingEngineChange: (engine: string) => void;
  engineLanguages: Record<string, string>;
  onEngineLanguageChange: (engine: string, language: string) => void;
  globalLanguage: string;
  localOnly?: boolean;
  showTiming?: boolean;
  showLanguageOverrides?: boolean;
  compact?: boolean;
  timingLabel?: string;
  languageLabelSuffix?: string;
  allowEmptySelection?: boolean;
}

export const PROPORTIONAL_TIMING_WARNING =
  '此模型未提供單字級時間戳記，字幕將自動改用段落比例時間分配。';

export function AsrEngineSelector({
  options,
  selectedEngines,
  onSelectedEnginesChange,
  timingEngine,
  onTimingEngineChange,
  engineLanguages,
  onEngineLanguageChange,
  globalLanguage,
  localOnly = false,
  showTiming = true,
  showLanguageOverrides = true,
  compact = false,
  timingLabel = '計時引擎（timing_engine）',
  languageLabelSuffix = '覆寫',
  allowEmptySelection = false,
}: AsrEngineSelectorProps) {
  const groupId = useId();
  const timingId = `${groupId}-timing`;
  const warningId = `${groupId}-warning`;
  const orderedSelected = selectedEngines
    .map((spec) => options.find((option) => option.spec === spec))
    .filter((option): option is AsrEngineOption => Boolean(option));
  const timingOption = options.find((option) => option.spec === timingEngine);
  const blockedCloudEngines = localOnly ? cloudEngineSpecs(selectedEngines, options) : [];

  useEffect(() => {
    if (showTiming && selectedEngines.length > 0 && !selectedEngines.includes(timingEngine)) {
      onTimingEngineChange(selectedEngines[0]);
    }
  }, [onTimingEngineChange, selectedEngines, showTiming, timingEngine]);

  const toggleEngine = (engine: string) => {
    if (selectedEngines.includes(engine)) {
      if (selectedEngines.length > 1 || allowEmptySelection) {
        onSelectedEnginesChange(selectedEngines.filter((item) => item !== engine));
      }
      return;
    }
    onSelectedEnginesChange([...selectedEngines, engine]);
  };

  return (
    <div className="flex flex-col gap-3">
      <fieldset className="min-w-0" aria-describedby={blockedCloudEngines.length ? warningId : undefined}>
        <legend className="mb-1.5 flex w-full items-center justify-between gap-2 flex-wrap text-ui-xs font-medium text-text-muted">
          <span>啟用的 ASR 引擎（至少一個）</span>
          <Link to="/studio/settings/asr" className="text-primary-accent hover:underline">
            管理 ASR 引擎
          </Link>
        </legend>
        <div className={`grid grid-cols-1 ${compact ? '' : 'sm:grid-cols-2'} gap-2`}>
          {options.map((option) => {
            const checked = selectedEngines.includes(option.spec);
            const lastChecked = checked && selectedEngines.length === 1 && !allowEmptySelection;
            const cloudLocked = localOnly && option.effective_locality === 'cloud';
            return (
              <label
                key={option.spec}
                className={`rounded-md border px-3 py-2 flex items-start gap-2.5 transition-colors ${
                  cloudLocked
                    ? 'border-danger/30 bg-danger-soft/30 cursor-not-allowed'
                    : checked
                      ? 'border-primary/50 bg-primary-soft/20 cursor-pointer'
                      : 'border-border bg-canvas hover:bg-surface-hover cursor-pointer'
                } ${lastChecked ? 'opacity-70 cursor-not-allowed' : ''}`}
              >
                <input
                  type="checkbox"
                  name="asr_engines"
                  aria-label={`啟用 ${option.spec} 引擎`}
                  checked={checked}
                  disabled={lastChecked || cloudLocked}
                  onChange={() => toggleEngine(option.spec)}
                  className="mt-0.5 w-4 h-4 shrink-0 rounded border-border bg-canvas text-primary disabled:opacity-60"
                />
                <span className="min-w-0 flex flex-col gap-1">
                  <span className="font-mono text-ui-sm text-text-main break-all">{option.spec}</span>
                  <span className="flex items-center gap-1.5 flex-wrap">
                    <LocalityBadge locality={option.effective_locality} locked={cloudLocked} />
                    {!option.supports_word_timestamps ? (
                      <span className="text-ui-xs text-amber-text">比例計時</span>
                    ) : null}
                    {option.model ? <span className="text-ui-xs text-text-muted">{option.model}</span> : null}
                  </span>
                </span>
              </label>
            );
          })}
        </div>
      </fieldset>

      {blockedCloudEngines.length > 0 ? (
        <p id={warningId} className="rounded-md border border-danger/40 bg-danger-soft px-3 py-2 text-ui-xs text-danger">
          僅限本機模式不可使用雲端 ASR：{blockedCloudEngines.join('、')}。請改選本機引擎或切換隱私模式。
        </p>
      ) : null}

      {showTiming ? (
        <div className="flex flex-col gap-1">
          <label htmlFor={timingId} className="text-ui-xs font-medium text-text-muted">
            {timingLabel}
          </label>
          <select
            id={timingId}
            name="timing_engine"
            aria-label="計時引擎"
            value={timingEngine}
            disabled={selectedEngines.length === 0}
            onChange={(event) => onTimingEngineChange(event.target.value)}
            className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono"
          >
            {orderedSelected.map((option) => (
              <option key={option.spec} value={option.spec}>{option.spec}</option>
            ))}
          </select>
          {timingOption && !timingOption.supports_word_timestamps ? (
            <p className="rounded-md border border-amber-line/50 bg-amber-bg/50 px-3 py-2 text-ui-xs text-amber-text">
              {PROPORTIONAL_TIMING_WARNING}
            </p>
          ) : null}
        </div>
      ) : null}

      {showLanguageOverrides && selectedEngines.length > 0 ? (
        <div className="flex flex-col gap-2 pt-2 border-t border-border/60">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="text-ui-xs font-medium text-text-muted">各引擎語言覆寫（選填）</span>
            <span className="text-ui-xs text-text-muted">未指定時跟隨全域設定</span>
          </div>
          <div className={`grid grid-cols-1 ${compact ? '' : 'sm:grid-cols-3'} gap-3`}>
            {selectedEngines.map((engine) => {
              const option = options.find((item) => item.spec === engine);
              const supportsAuto = option?.supports_auto_language ?? engine !== 'cohere';
              const languageOptions = supportsAuto ? LANGUAGE_OPTIONS : COHERE_LANGUAGE_OPTIONS;
              const value = engineLanguages[engine] ?? '';
              const hasCustom = Boolean(value) && !languageOptions.some((item) => item.value === value);
              const followLabel = !supportsAuto && globalLanguage === 'auto'
                ? '跟隨全域（將退回 zh）'
                : `跟隨全域（目前：${globalLanguage}）`;
              return (
                <label key={engine} className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted font-mono break-all">{engine} {languageLabelSuffix}</span>
                  <select
                    aria-label={`${engine} ${languageLabelSuffix}`}
                    name={`engine_language_${engine}`}
                    value={value}
                    onChange={(event) => onEngineLanguageChange(engine, event.target.value)}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                  >
                    <option value="">{followLabel}</option>
                    {languageOptions.map((item) => (
                      <option key={item.value} value={item.value}>{item.label}</option>
                    ))}
                    {hasCustom ? <option value={value}>{value}</option> : null}
                  </select>
                </label>
              );
            })}
          </div>
          <p className="text-ui-xs text-text-muted">Cohere 不支援自動偵測，全域為 auto 時將退回繁中 (zh)。</p>
        </div>
      ) : null}
    </div>
  );
}
