import { diffChars } from 'diff';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Schemas } from '../../api/client';

interface EngineDiffPanelProps {
  segment: Schemas['JobSegmentOut'];
  currentText: string;
  timingEngine?: string | null;
  onReplaceAll: (engineText: string) => void;
  onInsertSnippet: (snippet: string) => void;
}

interface EngineCardProps {
  engineName: string;
  rawText: string | null;
  currentText: string;
  isTimingEngine: boolean;
  showDiff: boolean;
  onReplaceAll: (engineText: string) => void;
  onInsertSnippet: (snippet: string) => void;
}

function EngineCard({
  engineName,
  rawText,
  currentText,
  isTimingEngine,
  showDiff,
  onReplaceAll,
  onInsertSnippet,
}: EngineCardProps) {
  const [rangeOpen, setRangeOpen] = useState(false);
  const [rangeStart, setRangeStart] = useState('0');
  const [rangeEnd, setRangeEnd] = useState('0');
  const [mouseSelection, setMouseSelection] = useState('');
  const textBoxRef = useRef<HTMLDivElement | null>(null);

  const text = rawText ?? '';

  useEffect(() => {
    setMouseSelection('');
    setRangeStart('0');
    setRangeEnd(String(text.length));
  }, [text]);

  const diffParts = useMemo(() => {
    if (!showDiff || !text) return null;
    return diffChars(text, currentText);
  }, [showDiff, text, currentText]);

  const parsedRange = useMemo(() => {
    const startNum = Number.parseInt(rangeStart, 10);
    const endNum = Number.parseInt(rangeEnd, 10);
    const safeStart = Number.isNaN(startNum) ? 0 : Math.max(0, Math.min(text.length, startNum));
    const safeEnd = Number.isNaN(endNum) ? safeStart : Math.max(0, Math.min(text.length, endNum));
    const lo = Math.min(safeStart, safeEnd);
    const hi = Math.max(safeStart, safeEnd);
    return { lo, hi, snippet: text.slice(lo, hi) };
  }, [rangeStart, rangeEnd, text]);

  const handleCaptureMouseSelection = () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !textBoxRef.current) {
      setMouseSelection('');
      return;
    }
    const anchorIn = textBoxRef.current.contains(sel.anchorNode);
    const focusIn = textBoxRef.current.contains(sel.focusNode);
    if (!anchorIn || !focusIn) {
      setMouseSelection('');
      return;
    }
    setMouseSelection(sel.toString());
  };

  return (
    <div
      data-testid={`engine-card-${engineName}`}
      className="flex flex-col min-h-0 bg-canvas border-b lg:border-b-0 border-border"
    >
      <div className="px-2.5 py-2 border-b border-border bg-surface-elevated flex items-center justify-between gap-1.5 flex-wrap shrink-0">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="font-mono text-ui-xs font-semibold text-text-main truncate">
            {engineName}
          </span>
          {isTimingEngine ? (
            <span className="px-1 py-0.5 rounded bg-canvas text-text-muted border border-border text-[10px] font-mono shrink-0">
              基準
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {!rangeOpen && mouseSelection.length > 0 ? (
            <button
              type="button"
              onClick={() => {
                onInsertSnippet(mouseSelection);
                setMouseSelection('');
              }}
              className="px-1.5 py-0.5 rounded-[4px] bg-primary text-on-primary text-ui-xs font-medium"
            >
              帶入選取片段
            </button>
          ) : null}
          <button
            type="button"
            disabled={!text}
            onClick={() => setRangeOpen((prev) => !prev)}
            aria-expanded={rangeOpen}
            className="px-1.5 py-0.5 rounded-[4px] border border-border bg-surface hover:border-primary-accent hover:text-primary-accent text-ui-xs text-text-muted disabled:opacity-40 disabled:cursor-not-allowed"
          >
            範圍選取
          </button>
          <button
            type="button"
            disabled={!text}
            onClick={() => onReplaceAll(text)}
            className="px-1.5 py-0.5 rounded-[4px] border border-border bg-surface hover:border-primary-accent hover:text-primary-accent text-ui-xs font-medium text-text-main disabled:opacity-40 disabled:cursor-not-allowed"
          >
            帶入整段
          </button>
        </div>
      </div>

      {rangeOpen && text ? (
        <div className="px-2.5 py-2 border-b border-border bg-surface flex flex-col gap-1.5 text-ui-xs shrink-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            <label className="inline-flex items-center gap-1 text-text-muted">
              <span>起始</span>
              <input
                type="number"
                aria-label="起始字元"
                min={0}
                max={text.length}
                value={rangeStart}
                onChange={(e) => setRangeStart(e.target.value)}
                className="w-14 h-6 px-1.5 rounded border border-border bg-canvas text-text-main font-mono tabular-nums"
              />
            </label>
            <label className="inline-flex items-center gap-1 text-text-muted">
              <span>結束</span>
              <input
                type="number"
                aria-label="結束字元"
                min={0}
                max={text.length}
                value={rangeEnd}
                onChange={(e) => setRangeEnd(e.target.value)}
                className="w-14 h-6 px-1.5 rounded border border-border bg-canvas text-text-main font-mono tabular-nums"
              />
            </label>
            <button
              type="button"
              disabled={!parsedRange.snippet}
              onClick={() => {
                if (parsedRange.snippet) {
                  onInsertSnippet(parsedRange.snippet);
                }
              }}
              className="px-2 py-0.5 rounded-[4px] bg-primary hover:bg-primary-hover text-on-primary font-medium disabled:opacity-40"
            >
              帶入選取片段
            </button>
          </div>
          <div className="text-text-muted truncate">
            預覽：
            <code
              data-testid="snippet-preview"
              className="font-mono text-text-main bg-canvas px-1 py-0.5 rounded border border-border"
            >
              {parsedRange.snippet || '（空）'}
            </code>
          </div>
        </div>
      ) : null}

      <div
        ref={textBoxRef}
        onMouseUp={handleCaptureMouseSelection}
        onKeyUp={handleCaptureMouseSelection}
        className="flex-1 overflow-y-auto p-2.5 font-mono text-mono-sm text-text-main leading-relaxed select-text"
      >
        {!text ? (
          <span className="text-text-muted text-ui-xs">（無輸出）</span>
        ) : diffParts ? (
          diffParts.map((part, idx) => {
            if (part.removed) {
              return (
                <span
                  key={idx}
                  className="bg-diff-del-bg text-diff-del-text px-0.5 rounded-[2px]"
                >
                  {part.value}
                </span>
              );
            }
            if (part.added) {
              return (
                <span
                  key={idx}
                  aria-hidden="true"
                  className="bg-diff-add-bg text-diff-add-text px-0.5 rounded-[2px] select-none"
                >
                  {part.value}
                </span>
              );
            }
            return <span key={idx}>{part.value}</span>;
          })
        ) : (
          <span>{text}</span>
        )}
      </div>
    </div>
  );
}

export function EngineDiffPanel({
  segment,
  currentText,
  timingEngine,
  onReplaceAll,
  onInsertSnippet,
}: EngineDiffPanelProps) {
  const [showDiff, setShowDiff] = useState(true);
  const engineEntries = Object.entries(segment.engine_texts ?? {});
  const gridColsClass =
    engineEntries.length <= 1
      ? 'grid-cols-1'
      : engineEntries.length === 2
        ? 'grid-cols-1 lg:grid-cols-2'
        : 'grid-cols-1 lg:grid-cols-3';

  return (
    <section aria-label="引擎原文對照" className="bg-surface flex flex-col min-h-0">
      <div className="px-3.5 py-2.5 border-b border-border bg-surface flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-headline text-ui-sm font-semibold text-text-main shrink-0">
            引擎原文對照
          </span>
          <span className="text-ui-xs text-text-muted font-mono truncate">
            {engineEntries.map(([name]) => name).join(' · ') || '無引擎資料'}
          </span>
        </div>
        <label className="inline-flex items-center gap-1.5 text-ui-xs text-text-muted cursor-pointer shrink-0">
          <input
            type="checkbox"
            checked={showDiff}
            onChange={(e) => setShowDiff(e.target.checked)}
            className="rounded border-border bg-canvas text-primary focus:ring-primary w-3.5 h-3.5"
          />
          <span>差異標示</span>
        </label>
      </div>

      {engineEntries.length === 0 ? (
        <div className="p-6 text-center text-ui-sm text-text-muted">此段落沒有引擎原文紀錄</div>
      ) : (
        <div className={`flex-1 min-h-0 grid ${gridColsClass} lg:divide-x divide-border overflow-y-auto`}>
          {engineEntries.map(([engineName, rawText], idx) => (
            <EngineCard
              key={engineName}
              engineName={engineName}
              rawText={rawText}
              currentText={currentText}
              isTimingEngine={
                timingEngine ? engineName === timingEngine : idx === 0
              }
              showDiff={showDiff}
              onReplaceAll={onReplaceAll}
              onInsertSnippet={onInsertSnippet}
            />
          ))}
        </div>
      )}
    </section>
  );
}
