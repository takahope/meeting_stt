import { useRef, useMemo, useState, type RefObject } from 'react';
import { ArrowRight, Check, RotateCcw, User } from 'lucide-react';
import type { Schemas } from '../../api/client';
import { Button } from '../ui/Button';
import { SegmentAudioBar } from './SegmentAudioBar';
import type { SegmentAudioPlayerController } from './useSegmentAudioPlayer';
import { formatTimeRange, getSpeakerLabel, splitTextWithCorrections } from './reviewUtils';

interface SegmentEditorPanelProps {
  segment: Schemas['JobSegmentOut'];
  currentText: string;
  isModified: boolean;
  isDone: boolean;
  hasNext: boolean;
  showSpeaker?: boolean;
  hasPlayableAudio: boolean;
  audioPlayer: SegmentAudioPlayerController;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  onChangeText: (nextText: string) => void;
  onRevert: () => void;
  onMarkDoneAndNext: () => void;
  onSelectionChange: (start: number, end: number) => void;
}

export function SegmentEditorPanel({
  segment,
  currentText,
  isModified,
  isDone,
  hasNext,
  showSpeaker = true,
  hasPlayableAudio,
  audioPlayer,
  textareaRef,
  onChangeText,
  onRevert,
  onMarkDoneAndNext,
  onSelectionChange,
}: SegmentEditorPanelProps) {
  const [activeTooltipKey, setActiveTooltipKey] = useState<string | null>(null);
  const highlightLayerRef = useRef<HTMLDivElement | null>(null);
  const speakerLabel = getSpeakerLabel(segment);
  const highlightRuns = useMemo(
    () => splitTextWithCorrections(currentText, segment.applied_corrections),
    [currentText, segment.applied_corrections],
  );

  const syncSelection = (el: HTMLTextAreaElement) => {
    onSelectionChange(el.selectionStart ?? currentText.length, el.selectionEnd ?? currentText.length);
  };

  const handleScrollSync = (e: React.UIEvent<HTMLTextAreaElement>) => {
    if (highlightLayerRef.current) {
      highlightLayerRef.current.scrollTop = e.currentTarget.scrollTop;
      highlightLayerRef.current.scrollLeft = e.currentTarget.scrollLeft;
    }
  };

  return (
    <section
      aria-label="定稿編輯區"
      className="bg-canvas border-r border-border flex flex-col min-h-0"
    >
      {/* 段落工具列 */}
      <div className="px-4 py-2.5 border-b border-border bg-surface flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 shrink-0">
          <span className="font-mono text-ui-sm font-semibold text-primary-accent tabular-nums">
            #{segment.segment_id}
          </span>
          <span className="text-ui-xs font-mono text-text-muted tabular-nums whitespace-nowrap">
            {formatTimeRange(segment.start, segment.end)}
          </span>
          {showSpeaker ? (
            <div className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-surface-elevated border border-border text-ui-xs font-medium text-text-main whitespace-nowrap">
              <User className="w-3.5 h-3.5 text-text-muted" aria-hidden="true" />
              <span>{speakerLabel}</span>
            </div>
          ) : null}
          {isDone ? (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-success-soft text-success border border-success/30 text-ui-xs font-medium">
              已完成
            </span>
          ) : null}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <Button
            variant="secondary"
            size="sm"
            onClick={onRevert}
            disabled={!isModified}
            title={isModified ? '還原為初始校正稿' : '本段尚未修改'}
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>還原此段</span>
          </Button>
          <Button
            variant="primary"
            size="sm"
            onClick={onMarkDoneAndNext}
            title={hasNext ? '標記完成並跳到下一段 (⌘↵)' : '標記本段完成 (⌘↵)'}
          >
            <Check className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{hasNext ? '標記完成並下一段' : '標記完成'}</span>
            <kbd className="ml-0.5 px-1 py-0 text-[10px] font-mono bg-canvas/30 border border-on-primary/30 rounded">
              ⌘↵
            </kbd>
          </Button>
        </div>
      </div>

      {/* 段落音訊播放列（位於工具列正下方、編輯框正上方） */}
      <SegmentAudioBar hasPlayableAudio={hasPlayableAudio} player={audioPlayer} />

      {/* 編輯主體 */}
      <div className="flex-1 overflow-y-auto p-5 flex flex-col gap-4">
        {/* 可編輯定稿區（層疊式：琥珀標記在下層，可編輯 textarea 在上層） */}
        <div className="rounded-md border border-border focus-within:border-primary-accent focus-within:ring-2 focus-within:ring-primary/30 bg-surface p-3.5">
          <div className="flex items-center justify-between gap-2 mb-2">
            <label
              htmlFor={`segment-editor-${segment.segment_id}`}
              className="text-ui-xs font-medium text-text-muted"
            >
              定稿內容（可直接編輯，點選琥珀色標記檢視校正來源）
            </label>
            <span className="text-ui-xs text-text-muted tabular-nums shrink-0">
              {currentText.length} 字
            </span>
          </div>

          {/* 層疊式編輯區：grid 堆疊讓兩個元素占同一格位 */}
          <div className="relative" style={{ display: 'grid' }}>
            {/* 琥珀標記高亮層（置於下層，aria-hidden） */}
            <div
              aria-hidden="true"
              ref={highlightLayerRef}
              className="p-0 font-mono text-mono-base text-transparent leading-relaxed whitespace-pre-wrap break-words pointer-events-none select-none overflow-hidden"
              style={{ gridArea: '1/1', minHeight: '7.5rem', wordBreak: 'break-word' }}
            >
              {highlightRuns.map((run) => {
                if (run.kind === 'text') {
                  return <span key={run.key}>{run.text}</span>;
                }
                return (
                  <span
                    key={run.key}
                    className="bg-amber-bg/80 border-b-2 border-amber-line rounded-t-[2px]"
                  >
                    {run.text}
                  </span>
                );
              })}
              {/* 尾部空格防止高度塌陷 */}
              {'\n '}
            </div>

            {/* 可編輯 textarea（置於上層，背景透明） */}
            <textarea
              ref={textareaRef}
              id={`segment-editor-${segment.segment_id}`}
              aria-label="定稿編輯內容"
              rows={5}
              value={currentText}
              onChange={(e) => {
                onChangeText(e.target.value);
                syncSelection(e.currentTarget);
              }}
              onScroll={handleScrollSync}
              onSelect={(e) => syncSelection(e.currentTarget)}
              onClick={(e) => syncSelection(e.currentTarget)}
              onKeyUp={(e) => syncSelection(e.currentTarget)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                  e.preventDefault();
                  e.stopPropagation();
                  onMarkDoneAndNext();
                }
              }}
              className="p-0 bg-transparent border-0 focus:ring-0 focus:outline-none font-mono text-mono-base text-text-main leading-relaxed whitespace-pre-wrap resize-none overflow-hidden relative"
              style={{
                gridArea: '1/1',
                background: 'transparent',
                zIndex: 1,
                wordBreak: 'break-word',
              }}
              placeholder="輸入本段定稿文字…"
            />
          </div>
        </div>

        {/* 校正明細表（含可存取的琥珀標記按鈕與 tooltip） */}
        {segment.applied_corrections.length > 0 ? (
          <div className="rounded-[6px] border border-border bg-surface overflow-hidden">
            <div className="px-3 py-2 border-b border-border flex items-center justify-between bg-surface-elevated">
              <span className="font-headline text-ui-xs font-semibold text-text-main">
                本段 LLM／詞庫校正明細（{segment.applied_corrections.length} 處）
              </span>
              <span className="text-ui-xs text-text-muted">送出定稿後將自動學習誤聽別名</span>
            </div>
            <div className="divide-y divide-border text-ui-sm">
              {segment.applied_corrections.map((corr, idx) => {
                const tooltipKey = `corr-${idx}`;
                const isTooltipOpen = activeTooltipKey === tooltipKey;
                const canUndo =
                  corr.corrected_span.length > 0 && currentText.includes(corr.corrected_span);
                return (
                  <div
                    key={`${corr.wrong_span}-${corr.corrected_span}-${idx}`}
                    className="px-3 py-2 flex items-center justify-between gap-3"
                  >
                    <div className="flex items-center gap-2 min-w-0 flex-wrap">
                      <span className="font-mono text-text-muted line-through">
                        {corr.wrong_span}
                      </span>
                      <ArrowRight className="w-3.5 h-3.5 text-text-muted shrink-0" aria-hidden="true" />
                      {/* 可存取的琥珀標記按鈕 — 滑過或聚焦顯示 tooltip */}
                      <span className="relative inline-block">
                        <button
                          type="button"
                          aria-label={`校正標記：${corr.corrected_span}`}
                          aria-describedby={isTooltipOpen ? `${tooltipKey}-tip` : undefined}
                          onMouseEnter={() => setActiveTooltipKey(tooltipKey)}
                          onMouseLeave={() =>
                            setActiveTooltipKey((prev) => (prev === tooltipKey ? null : prev))
                          }
                          onFocus={() => setActiveTooltipKey(tooltipKey)}
                          onBlur={() =>
                            setActiveTooltipKey((prev) => (prev === tooltipKey ? null : prev))
                          }
                          onKeyDown={(e) => {
                            if (e.key === 'Escape') {
                              setActiveTooltipKey(null);
                            }
                          }}
                          className="bg-amber-bg border-b-2 border-amber-line text-amber-text px-0.5 rounded-t-[2px] cursor-pointer inline font-mono"
                        >
                          {corr.corrected_span}
                        </button>
                        {isTooltipOpen ? (
                          <span
                            id={`${tooltipKey}-tip`}
                            role="tooltip"
                            className="absolute left-0 top-full mt-1.5 z-30 w-72 rounded-md bg-surface-elevated border border-border shadow-lg p-2.5 text-ui-xs font-ui block text-left"
                          >
                            <span className="flex items-center gap-1.5 pb-1.5 border-b border-border flex-wrap">
                              <span className="font-medium text-text-main">
                                原文「
                                <span className="line-through text-danger">
                                  {corr.wrong_span}
                                </span>
                                」→「
                                <span className="text-success font-semibold">
                                  {corr.corrected_span}
                                </span>
                                」
                              </span>
                            </span>
                            <span className="flex items-center justify-between pt-1.5 text-text-muted tabular-nums">
                              <span>
                                來源：
                                <code className="font-mono text-text-main bg-canvas px-1 rounded">
                                  {corr.correction_source}
                                </code>
                              </span>
                              <span>
                                信心：
                                <strong className="text-text-main">{corr.confidence}</strong>
                              </span>
                            </span>
                          </span>
                        ) : null}
                      </span>
                    </div>
                    <div className="flex items-center gap-3 text-ui-xs text-text-muted tabular-nums shrink-0">
                      <span className="px-1.5 py-0.5 rounded-[4px] bg-canvas border border-border font-mono">
                        {corr.correction_source}
                      </span>
                      <span>信心 {corr.confidence}</span>
                      {canUndo ? (
                        <button
                          type="button"
                          onClick={() =>
                            onChangeText(
                              currentText.replace(corr.corrected_span, corr.wrong_span),
                            )
                          }
                          className="text-danger hover:underline"
                        >
                          撤銷
                        </button>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ) : null}
      </div>
    </section>
  );
}
