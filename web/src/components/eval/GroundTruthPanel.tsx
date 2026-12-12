import { FileText, Play, Trash2, Upload } from 'lucide-react';
import { useId, useRef, useState, type ChangeEvent, type DragEvent } from 'react';
import { Button } from '../ui/Button';
import { Spinner } from '../ui/Spinner';

const ALLOWED_FILE_PATTERN = /\.(txt|md)$/i;

async function readTextFile(file: File): Promise<string> {
  if (typeof file.text === 'function') {
    return file.text();
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : '');
    reader.onerror = () => reject(reader.error ?? new Error('讀取檔案失敗'));
    reader.readAsText(file, 'utf-8');
  });
}

export interface GroundTruthPanelProps {
  referenceText: string;
  onReferenceTextChange: (value: string) => void;
  domain: string;
  onDomainChange: (value: string) => void;
  onRunEval: () => void;
  isEvalPending: boolean;
}

export function GroundTruthPanel({
  referenceText,
  onReferenceTextChange,
  domain,
  onDomainChange,
  onRunEval,
  isEvalPending,
}: GroundTruthPanelProps) {
  const fileInputId = useId();
  const domainInputId = useId();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [loadedFileName, setLoadedFileName] = useState<string | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);

  const trimmedLength = referenceText.trim().length;
  const charCount = referenceText.length;

  async function handleFile(file: File | undefined) {
    if (!file) return;
    setFileError(null);

    if (!ALLOWED_FILE_PATTERN.test(file.name)) {
      setFileError(`不支援的檔案格式「${file.name}」，請選擇 .txt 或 .md 純文字檔。`);
      return;
    }

    try {
      const content = await readTextFile(file);
      onReferenceTextChange(content);
      setLoadedFileName(file.name);
    } catch {
      setFileError(`無法讀取檔案「${file.name}」，請確認檔案為 UTF-8 文字檔。`);
    }
  }

  function handleFileInputChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    void handleFile(file);
    e.target.value = '';
  }

  function handleDragEnter(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(true);
  }

  function handleDragOver(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    if (!isDragging) setIsDragging(true);
  }

  function handleDragLeave(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
    setIsDragging(false);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0];
    void handleFile(file);
  }

  return (
    <section
      className="bg-surface flex flex-col min-h-0 p-4 gap-3 border-r border-border"
      aria-label="正確稿輸入區"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <h2 className="text-ui-md font-semibold text-text-main">正確稿（Ground Truth）</h2>
          {loadedFileName ? (
            <span
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-primary-soft text-primary-accent text-ui-xs font-mono truncate max-w-[160px]"
              title={loadedFileName}
            >
              <FileText className="w-3 h-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{loadedFileName}</span>
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <span className="text-ui-xs text-text-muted tabular-nums">
            已輸入 {charCount.toLocaleString()} 字
          </span>
          {charCount > 0 ? (
            <button
              type="button"
              onClick={() => {
                onReferenceTextChange('');
                setLoadedFileName(null);
                setFileError(null);
              }}
              className="text-ui-xs text-text-muted hover:text-danger inline-flex items-center gap-1 px-1.5 py-0.5 rounded hover:bg-surface-hover transition-colors"
              aria-label="清空正確稿"
            >
              <Trash2 className="w-3 h-3" aria-hidden="true" />
              <span>清空</span>
            </button>
          ) : null}
        </div>
      </div>

      {/* 檔案選擇與拖放上傳區（於瀏覽器端讀取為文字） */}
      <div
        data-testid="ground-truth-dropzone"
        onDragEnter={handleDragEnter}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={`rounded-md border border-dashed px-3 py-2.5 flex items-center justify-between gap-3 transition-colors ${
          isDragging
            ? 'border-primary bg-primary-soft/30'
            : 'border-border bg-canvas/60 hover:border-text-muted/60'
        }`}
      >
        <div className="flex items-center gap-2 min-w-0 text-ui-xs text-text-muted">
          <Upload className="w-4 h-4 shrink-0 text-text-muted" aria-hidden="true" />
          <span className="truncate">拖放 .txt / .md 至此，或選擇檔案於本機讀取</span>
        </div>
        <input
          ref={fileInputRef}
          id={fileInputId}
          type="file"
          accept=".txt,.md,text/plain,text/markdown"
          aria-label="上傳正確稿檔案"
          onChange={handleFileInputChange}
          className="sr-only"
        />
        <Button
          variant="secondary"
          size="sm"
          onClick={() => fileInputRef.current?.click()}
          className="shrink-0"
        >
          選擇檔案
        </Button>
      </div>

      {fileError ? (
        <div
          role="alert"
          className="rounded-md border border-danger/40 bg-danger-soft px-3 py-2 text-ui-xs text-danger"
        >
          {fileError}
        </div>
      ) : null}

      <textarea
        aria-label="正確稿文字區"
        value={referenceText}
        onChange={(e) => {
          onReferenceTextChange(e.target.value);
          if (loadedFileName) setLoadedFileName(null);
        }}
        placeholder="[主持人] 請各組依序回報本週重大告警處理情形。&#10;[資安組 林工程師] 本週已完成零信任架構身分驗證閘道器切換與 EDR 代理程式升級。"
        className="flex-1 min-h-[260px] w-full rounded-md bg-canvas border border-border p-3.5 font-mono text-mono-sm text-text-main leading-relaxed resize-none focus:border-primary focus:ring-2 focus:ring-primary/30"
      />

      <div className="flex flex-col gap-2.5 pt-1 border-t border-border">
        <div className="flex items-center gap-2">
          <label htmlFor={domainInputId} className="text-ui-xs text-text-muted shrink-0">
            詞庫領域
          </label>
          <input
            id={domainInputId}
            type="text"
            value={domain}
            onChange={(e) => onDomainChange(e.target.value)}
            placeholder="選填（預設沿用服務有效領域）"
            className="flex-1 h-7 rounded-md bg-canvas border border-border px-2.5 text-ui-xs text-text-main placeholder:text-text-muted/70 focus:border-primary focus:ring-2 focus:ring-primary/30"
          />
        </div>

        <Button
          variant="primary"
          size="md"
          disabled={trimmedLength === 0 || isEvalPending}
          aria-busy={isEvalPending}
          onClick={onRunEval}
          className="w-full"
        >
          {isEvalPending ? (
            <Spinner label="量測中…" className="text-on-primary" />
          ) : (
            <>
              <Play className="w-3.5 h-3.5" aria-hidden="true" />
              <span>執行唯讀量測</span>
            </>
          )}
        </Button>
      </div>
    </section>
  );
}
