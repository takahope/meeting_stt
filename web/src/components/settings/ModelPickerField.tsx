import { useId } from 'react';
import { RefreshCw } from 'lucide-react';
import { Button } from '../ui/Button';

interface ModelPickerFieldProps {
  value: string;
  onChange: (nextModel: string) => void;
  label?: string;
  placeholder?: string;
  inputName?: string;
  required?: boolean;
  disabled?: boolean;
  loadingModels: boolean;
  onLoadModels: () => void;
  models: string[];
  recommendedModels?: string[];
  modelsLatencyMs?: number | null;
  modelsError?: string | null;
  hasLoadedModels: boolean;
  recommendedGroupLabel?: string;
  otherGroupLabel?: string;
  inputClassName?: string;
}

export function ModelPickerField({
  value,
  onChange,
  label = '模型名稱',
  placeholder,
  inputName = 'model',
  required = false,
  disabled = false,
  loadingModels,
  onLoadModels,
  models,
  recommendedModels = [],
  modelsLatencyMs = null,
  modelsError = null,
  hasLoadedModels,
  recommendedGroupLabel = '建議模型',
  otherGroupLabel = '其他可用模型',
  inputClassName = 'h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus-visible:border-primary focus-visible:outline-2 focus-visible:outline-primary/40 focus-visible:outline-offset-1',
}: ModelPickerFieldProps) {
  const inputId = useId();
  const selectId = useId();

  const recommendedSet = new Set(recommendedModels);
  const groupedRecommended = models.filter((model) => recommendedSet.has(model));
  const groupedOthers = models.filter((model) => !recommendedSet.has(model));
  const useGroups = groupedRecommended.length > 0 && groupedOthers.length > 0;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={inputId} className="text-ui-xs font-medium text-text-muted">
          {label}
        </label>
        <Button
          variant="secondary"
          size="sm"
          onClick={onLoadModels}
          disabled={disabled || loadingModels}
        >
          <RefreshCw
            className={`w-3.5 h-3.5 ${loadingModels ? 'animate-spin' : ''}`}
            aria-hidden="true"
          />
          <span>{loadingModels ? '載入中…' : '載入模型'}</span>
        </Button>
      </div>

      <input
        id={inputId}
        name={inputName}
        type="text"
        required={required}
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className={inputClassName}
      />

      {modelsError ? (
        <div
          role="status"
          className="rounded-md border border-danger/40 bg-danger-soft/50 px-2.5 py-2 text-ui-xs text-danger break-words"
        >
          <p>{modelsError}</p>
          <p className="mt-0.5 text-text-muted">仍可手動輸入模型名稱。</p>
        </div>
      ) : null}

      {!modelsError && hasLoadedModels && models.length === 0 ? (
        <p role="status" className="text-ui-xs text-text-muted">
          端點未回傳任何可用模型，請手動輸入模型名稱。
        </p>
      ) : null}

      {models.length > 0 ? (
        <div className="flex flex-col gap-1 pt-0.5">
          <div className="flex items-center justify-between gap-2 text-ui-xs text-text-muted">
            <label htmlFor={selectId}>從已載入模型選擇</label>
            <span className="font-mono tabular-nums">
              已載入 {models.length} 個可用模型
              {modelsLatencyMs !== null ? ` · ${Math.round(modelsLatencyMs)} ms` : ''}
            </span>
          </div>
          <select
            id={selectId}
            aria-label="從已載入模型選擇"
            value={models.includes(value) ? value : ''}
            onChange={(event) => {
              if (event.target.value) onChange(event.target.value);
            }}
            className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus-visible:border-primary focus-visible:outline-2 focus-visible:outline-primary/40 focus-visible:outline-offset-1"
          >
            <option value="">（選擇偵測到的模型）</option>
            {useGroups ? (
              <>
                <optgroup label={recommendedGroupLabel}>
                  {groupedRecommended.map((model) => (
                    <option key={model} value={model}>
                      {model}
                    </option>
                  ))}
                </optgroup>
                <optgroup label={otherGroupLabel}>
                  {groupedOthers.map((model) => (
                    <option key={model} value={model}>
                      {model}
                    </option>
                  ))}
                </optgroup>
              </>
            ) : (
              models.map((model) => (
                <option key={model} value={model}>
                  {model}
                </option>
              ))
            )}
          </select>
        </div>
      ) : null}
    </div>
  );
}
