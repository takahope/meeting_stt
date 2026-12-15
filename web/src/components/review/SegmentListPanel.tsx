import { useEffect, useMemo, useRef, useState } from 'react';
import { CheckCircle2, Pause, Play } from 'lucide-react';
import type { Schemas } from '../../api/client';
import { formatTimeRange, getInitialSegmentText, getSpeakerLabel } from './reviewUtils';

type ListFilter = 'all' | 'pending' | 'modified';

interface SegmentListPanelProps {
  segments: Schemas['JobSegmentOut'][];
  selectedId: string;
  edits: Record<string, string>;
  doneSet: Set<string>;
  timingEngine?: string | null;
  showSpeaker?: boolean;
  hasPlayableAudio?: boolean;
  playingSegmentId?: string | null;
  onSelect: (segId: string) => void;
  onToggleDone: (segId: string) => void;
  onTogglePlaySegment?: (segment: Schemas['JobSegmentOut']) => void;
}

export function SegmentListPanel({
  segments,
  selectedId,
  edits,
  doneSet,
  timingEngine,
  showSpeaker = true,
  hasPlayableAudio = false,
  playingSegmentId = null,
  onSelect,
  onToggleDone,
  onTogglePlaySegment,
}: SegmentListPanelProps) {
  const [filter, setFilter] = useState<ListFilter>('all');
  const itemRefs = useRef<Map<string, HTMLDivElement>>(new Map());

  useEffect(() => {
    const el = itemRefs.current.get(selectedId);
    el?.scrollIntoView?.({ block: 'nearest' });
  }, [selectedId]);

  const counts = useMemo(() => {
    let pending = 0;
    let modified = 0;
    for (const seg of segments) {
      const id = String(seg.segment_id);
      const initial = getInitialSegmentText(seg, timingEngine);
      const current = edits[id] ?? initial;
      if (!doneSet.has(id)) pending += 1;
      if (current !== initial) modified += 1;
    }
    return { all: segments.length, pending, modified };
  }, [segments, edits, doneSet, timingEngine]);

  const filteredSegments = useMemo(() => {
    if (filter === 'all') return segments;
    return segments.filter((seg) => {
      const id = String(seg.segment_id);
      if (filter === 'pending') return !doneSet.has(id);
      const initial = getInitialSegmentText(seg, timingEngine);
      return (edits[id] ?? initial) !== initial;
    });
  }, [segments, filter, edits, doneSet, timingEngine]);

  return (
    <section
      aria-label="段落清單"
      className="bg-surface border-r border-border flex flex-col min-h-0"
    >
      <div className="p-3 border-b border-border flex flex-col gap-2 shrink-0">
        <div className="flex items-center justify-between">
          <span className="font-headline text-ui-sm font-semibold text-text-main">段落清單</span>
          <span className="text-ui-xs text-text-muted tabular-nums">共 {segments.length} 段</span>
        </div>
        <div
          role="group"
          aria-label="段落篩選"
          className="grid grid-cols-3 gap-1 bg-canvas p-0.5 rounded-[6px] border border-border text-ui-xs"
        >
          <button
            type="button"
            onClick={() => setFilter('all')}
            aria-pressed={filter === 'all'}
            className={`py-1 rounded-[4px] transition-colors ${
              filter === 'all'
                ? 'bg-primary-soft text-primary-accent font-medium'
                : 'text-text-muted hover:text-text-main'
            }`}
          >
            全部 {counts.all}
          </button>
          <button
            type="button"
            onClick={() => setFilter('pending')}
            aria-pressed={filter === 'pending'}
            className={`py-1 rounded-[4px] transition-colors ${
              filter === 'pending'
                ? 'bg-primary-soft text-primary-accent font-medium'
                : 'text-text-muted hover:text-text-main'
            }`}
          >
            待審 {counts.pending}
          </button>
          <button
            type="button"
            onClick={() => setFilter('modified')}
            aria-pressed={filter === 'modified'}
            className={`py-1 rounded-[4px] transition-colors ${
              filter === 'modified'
                ? 'bg-primary-soft text-primary-accent font-medium'
                : 'text-text-muted hover:text-text-main'
            }`}
          >
            已改 {counts.modified}
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto divide-y divide-border" role="list">
        {filteredSegments.length === 0 ? (
          <div className="p-6 text-center text-ui-sm text-text-muted">沒有符合篩選條件的段落</div>
        ) : (
          filteredSegments.map((seg) => {
            const segId = String(seg.segment_id);
            const initialText = getInitialSegmentText(seg, timingEngine);
            const currentText = edits[segId] ?? initialText;
            const isModified = currentText !== initialText;
            const isDone = doneSet.has(segId);
            const isActive = segId === selectedId;
            const isRowPlaying = hasPlayableAudio && playingSegmentId === segId;
            const speakerLabel = getSpeakerLabel(seg);
            const correctionCount = seg.applied_corrections.length;

            return (
              <div
                key={segId}
                role="listitem"
                ref={(node) => {
                  if (node) {
                    itemRefs.current.set(segId, node);
                  } else {
                    itemRefs.current.delete(segId);
                  }
                }}
                className={`flex items-start gap-2 px-3 py-2.5 transition-colors border-l-2 ${
                  isActive
                    ? 'bg-primary-soft/60 border-l-primary-accent'
                    : 'border-l-transparent hover:bg-surface-hover'
                }`}
              >
                <button
                  type="button"
                  onClick={() => onSelect(segId)}
                  aria-current={isActive ? 'true' : undefined}
                  className="flex-1 min-w-0 text-left rounded-sm focus-visible:outline-2 focus-visible:outline-primary"
                >
                  <div className="flex items-center gap-1.5 text-ui-xs text-text-muted tabular-nums">
                    <span
                      className={`font-mono font-semibold ${
                        isActive ? 'text-primary-accent' : 'text-text-main'
                      }`}
                    >
                      #{seg.segment_id}
                    </span>
                    <span className="font-mono shrink-0">
                      {formatTimeRange(seg.start, seg.end)}
                    </span>
                    {showSpeaker ? (
                      <span className="truncate font-medium text-text-main/90">{speakerLabel}</span>
                    ) : null}
                  </div>

                  <p
                    className={`text-ui-sm truncate mt-1 ${
                      isActive ? 'text-text-main' : 'text-text-muted'
                    }`}
                  >
                    {currentText || '（空白段落）'}
                  </p>

                  {correctionCount > 0 || isModified ? (
                    <div className="flex items-center gap-1.5 mt-1.5 flex-wrap">
                      {correctionCount > 0 ? (
                        <span className="inline-flex items-center px-1.5 py-0.5 rounded-[4px] bg-amber-bg text-amber-text border border-amber-line/40 text-ui-xs tabular-nums">
                          {correctionCount} 處校正
                        </span>
                      ) : null}
                      {isModified ? (
                        <span className="inline-flex items-center gap-1 text-ui-xs text-primary-accent font-medium">
                          <span
                            className="w-1.5 h-1.5 rounded-full bg-primary-accent"
                            aria-hidden="true"
                          />
                          已修改
                        </span>
                      ) : null}
                    </div>
                  ) : null}
                </button>

                {hasPlayableAudio ? (
                  <button
                    type="button"
                    aria-label={
                      isRowPlaying
                        ? `暫停第 #${seg.segment_id} 段錄音`
                        : `播放第 #${seg.segment_id} 段錄音`
                    }
                    aria-pressed={isRowPlaying}
                    data-playing={isRowPlaying ? 'true' : undefined}
                    title={isRowPlaying ? '暫停播放' : '播放此段錄音'}
                    onClick={(e) => {
                      e.stopPropagation();
                      onTogglePlaySegment?.(seg);
                    }}
                    className={`mt-0.5 w-6 h-6 rounded-full shrink-0 flex items-center justify-center transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                      isRowPlaying
                        ? 'bg-primary text-on-primary shadow-sm'
                        : 'text-text-muted hover:text-primary-accent hover:bg-surface-elevated'
                    }`}
                  >
                    {isRowPlaying ? (
                      <Pause className="w-3 h-3" aria-hidden="true" />
                    ) : (
                      <Play className="w-3 h-3 translate-x-[0.5px]" aria-hidden="true" />
                    )}
                  </button>
                ) : null}

                {/* 圓形勾選圖示（保留 role=checkbox 語意供輔助科技與測試使用） */}
                <div
                  role="checkbox"
                  aria-checked={isDone}
                  aria-label={`標記第 ${seg.segment_id} 段為已完成`}
                  tabIndex={0}
                  onClick={() => onToggleDone(segId)}
                  onKeyDown={(e) => {
                    if (e.key === ' ' || e.key === 'Enter') {
                      e.preventDefault();
                      e.stopPropagation();
                      onToggleDone(segId);
                    }
                  }}
                  title={isDone ? '取消完成標記' : '標記為已完成'}
                  className={`mt-0.5 w-5 h-5 rounded-full shrink-0 cursor-pointer flex items-center justify-center transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                    isDone ? 'text-success' : 'text-border hover:text-text-muted'
                  }`}
                >
                  <CheckCircle2 className="w-full h-full" aria-hidden="true" />
                </div>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}
