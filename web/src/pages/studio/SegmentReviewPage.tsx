import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, CheckCircle2, Save } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { EngineDiffPanel } from '../../components/review/EngineDiffPanel';
import {
  DraftConflictBanner,
  FinalResultModal,
  ShortcutHelpModal,
} from '../../components/review/ReviewModals';
import { SegmentEditorPanel } from '../../components/review/SegmentEditorPanel';
import { SegmentListPanel } from '../../components/review/SegmentListPanel';
import { useSegmentAudioPlayer } from '../../components/review/useSegmentAudioPlayer';
import {
  applyTextInsertion,
  buildServerBaseline,
  clearReviewDraft,
  detectDraftConflict,
  getInitialSegmentText,
  loadReviewDraft,
  saveReviewDraft,
  type ReviewDraft,
} from '../../components/review/reviewUtils';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { useToast } from '../../context/ToastContext';

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName.toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return true;
  return target.closest('[contenteditable="true"], [contenteditable=""]') !== null;
}

export function SegmentReviewPage() {
  const { id: jobId = '' } = useParams<{ id: string }>();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [selectedId, setSelectedId] = useState<string>('');
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [doneIds, setDoneIds] = useState<string[]>([]);
  const [baseline, setBaseline] = useState<Record<string, string>>({});
  const [conflictDraft, setConflictDraft] = useState<ReviewDraft | null>(null);
  const [lastSavedAt, setLastSavedAt] = useState<string>('');
  const [shortcutModalOpen, setShortcutModalOpen] = useState(false);
  const [finalResult, setFinalResult] = useState<Schemas['PutJobFinalResponse'] | null>(null);
  const [resultModalOpen, setResultModalOpen] = useState(false);
  // 最近一次成功送出的段落內容；內容未再變動前不可重複送出，避免軌道 B 對同一份編輯重複學習
  const [submittedSnapshot, setSubmittedSnapshot] = useState<string | null>(null);

  const initializedJobRef = useRef<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const selectionRangeRef = useRef<{ start: number; end: number; touched: boolean }>({
    start: 0,
    end: 0,
    touched: false,
  });

  const jobQuery = useQuery({
    queryKey: ['job', jobId],
    queryFn: () => apiRequest<Schemas['JobOut']>(`/api/v1/jobs/${jobId}`),
    enabled: Boolean(jobId),
  });

  const segmentsQuery = useQuery({
    queryKey: ['job-segments', jobId],
    queryFn: () => apiRequest<Schemas['JobSegmentsResponse']>(`/api/v1/jobs/${jobId}/segments`),
    enabled: Boolean(jobId),
  });

  const job = jobQuery.data;
  const pageTitle = job?.title || job?.output_stem || job?.audio_uri || jobId;
  const timingEngine =
    typeof job?.request_params?.timing_engine === 'string'
      ? job.request_params.timing_engine
      : null;

  const segments = useMemo(() => segmentsQuery.data?.segments ?? [], [segmentsQuery.data]);
  const doneSet = useMemo(() => new Set(doneIds), [doneIds]);
  const showSpeaker =
    job?.diarization_enabled !== false && segmentsQuery.data?.diarization_backend !== 'none';
  const hasPlayableAudio = Boolean(job?.has_playable_audio);

  // 初次載入段落與草稿、檢查伺服器版本衝突（等待 job 載入完成以取得 timing_engine）
  useEffect(() => {
    if (!jobId || !segmentsQuery.data || jobQuery.isPending) return;
    if (initializedJobRef.current === jobId) return;
    initializedJobRef.current = jobId;

    const loadedSegments = segmentsQuery.data.segments;
    const serverBaseline = buildServerBaseline(loadedSegments, timingEngine);
    setBaseline(serverBaseline);

    if (loadedSegments.length > 0) {
      setSelectedId(String(loadedSegments[0].segment_id));
    }

    const existing = loadReviewDraft(jobId);
    if (!existing) {
      setEdits({});
      setDoneIds([]);
      setConflictDraft(null);
      return;
    }

    if (detectDraftConflict(existing, serverBaseline)) {
      setConflictDraft(existing);
      setEdits({});
      setDoneIds([]);
      return;
    }

    setEdits(existing.edits);
    setDoneIds(existing.doneIds);
    setLastSavedAt(existing.updatedAt);
    setConflictDraft(null);
  }, [jobId, segmentsQuery.data, jobQuery.isPending, timingEngine]);

  const persistDraft = useCallback(
    (nextEdits: Record<string, string>, nextDoneIds: string[], nextBaseline: Record<string, string>) => {
      if (!jobId) return;
      const nowIso = new Date().toISOString();
      saveReviewDraft(jobId, {
        version: 1,
        updatedAt: nowIso,
        edits: nextEdits,
        doneIds: nextDoneIds,
        baseline: nextBaseline,
      });
      setLastSavedAt(nowIso);
    },
    [jobId],
  );

  const handleKeepDraft = () => {
    if (!conflictDraft) return;
    const nextEdits = { ...conflictDraft.edits };
    const nextDoneIds = [...conflictDraft.doneIds];
    setEdits(nextEdits);
    setDoneIds(nextDoneIds);
    setConflictDraft(null);
    persistDraft(nextEdits, nextDoneIds, baseline);
  };

  const handleUseServer = () => {
    setEdits({});
    setDoneIds([]);
    setConflictDraft(null);
    setLastSavedAt('');
    clearReviewDraft(jobId);
  };

  const currentIndex = useMemo(
    () => segments.findIndex((seg) => String(seg.segment_id) === selectedId),
    [segments, selectedId],
  );
  const currentSegment = currentIndex >= 0 ? segments[currentIndex] : segments[0];
  const currentSegId = currentSegment ? String(currentSegment.segment_id) : '';
  const currentInitialText = currentSegment
    ? getInitialSegmentText(currentSegment, timingEngine)
    : '';
  const currentText = currentSegId ? (edits[currentSegId] ?? currentInitialText) : '';
  const currentIsModified = currentSegId ? currentText !== currentInitialText : false;

  const changedSegments = useMemo(() => {
    const changed: Record<string, string> = {};
    for (const seg of segments) {
      const segId = String(seg.segment_id);
      const initial = getInitialSegmentText(seg, timingEngine);
      const current = edits[segId] ?? initial;
      if (current !== initial) {
        changed[segId] = current;
      }
    }
    return changed;
  }, [segments, edits, timingEngine]);

  const modifiedCount = Object.keys(changedSegments).length;
  const changedSnapshot = useMemo(() => JSON.stringify(changedSegments), [changedSegments]);
  const alreadySubmitted = submittedSnapshot !== null && submittedSnapshot === changedSnapshot;
  // 軌道 B 學習以 llm_corrected_text 為比對基準（未融合時存的是後備文字）；整份任務都沒有時後端會回 400
  const hasLlmCorrection = useMemo(
    () => segments.some((seg) => seg.llm_corrected_text !== null && seg.llm_corrected_text !== undefined),
    [segments],
  );
  const submitBlockedReason =
    segments.length > 0 && !hasLlmCorrection
      ? '此任務沒有 LLM 校正稿可供比對（任務未跑完或資料缺失），無法送出定稿學習詞庫'
      : null;
  const doneCount = useMemo(
    () => segments.filter((seg) => doneSet.has(String(seg.segment_id))).length,
    [segments, doneSet],
  );
  const doneProgressPct =
    segments.length > 0 ? Math.round((doneCount / segments.length) * 100) : 0;

  const updateSegmentText = useCallback(
    (segId: string, initialText: string, nextText: string) => {
      setEdits((prev) => {
        const nextEdits = { ...prev };
        if (nextText === initialText) {
          delete nextEdits[segId];
        } else {
          nextEdits[segId] = nextText;
        }
        if (!conflictDraft) {
          persistDraft(nextEdits, doneIds, baseline);
        }
        return nextEdits;
      });
    },
    [baseline, conflictDraft, doneIds, persistDraft],
  );

  const handleSelectSegment = useCallback((segId: string) => {
    setSelectedId(segId);
    selectionRangeRef.current = { start: 0, end: 0, touched: false };
  }, []);

  const audioPlayer = useSegmentAudioPlayer({
    jobId,
    hasPlayableAudio,
    segment: currentSegment,
    onSelectSegment: handleSelectSegment,
  });

  // 解構穩定的播控回呼與非高頻狀態，避免 timeupdate 更新 currentTime 時重綁全域鍵盤監聽器
  const {
    isClipPlayable,
    isLoadingToken,
    audioError,
    togglePlayPause,
    replaySegment,
    seekBackward,
    toggleLoop,
  } = audioPlayer;

  const handleToggleDone = useCallback(
    (segId: string) => {
      setDoneIds((prev) => {
        const set = new Set(prev);
        if (set.has(segId)) {
          set.delete(segId);
        } else {
          set.add(segId);
        }
        const nextDone = Array.from(set);
        if (!conflictDraft) {
          persistDraft(edits, nextDone, baseline);
        }
        return nextDone;
      });
    },
    [baseline, conflictDraft, edits, persistDraft],
  );

  const handleMarkDoneAndNext = useCallback(() => {
    if (!currentSegment) return;
    const segId = String(currentSegment.segment_id);
    setDoneIds((prev) => {
      const nextDone = prev.includes(segId) ? prev : [...prev, segId];
      if (!conflictDraft) {
        persistDraft(edits, nextDone, baseline);
      }
      return nextDone;
    });
    if (currentIndex >= 0 && currentIndex < segments.length - 1) {
      handleSelectSegment(String(segments[currentIndex + 1].segment_id));
    }
  }, [
    baseline,
    conflictDraft,
    currentIndex,
    currentSegment,
    edits,
    handleSelectSegment,
    persistDraft,
    segments,
  ]);

  const handleInsertSnippet = useCallback(
    (snippet: string) => {
      if (!currentSegment || !snippet) return;
      const el = textareaRef.current;
      const domStart = el?.selectionStart;
      const domEnd = el?.selectionEnd;
      const hasRange =
        typeof domStart === 'number' && typeof domEnd === 'number' && domStart !== domEnd;

      const start = hasRange
        ? domStart
        : selectionRangeRef.current.touched && typeof domStart === 'number'
          ? domStart
          : currentText.length;
      const end = hasRange
        ? domEnd
        : selectionRangeRef.current.touched && typeof domEnd === 'number'
          ? domEnd
          : currentText.length;

      const { nextText, nextCursor } = applyTextInsertion(currentText, snippet, start, end);
      updateSegmentText(currentSegId, currentInitialText, nextText);

      selectionRangeRef.current = { start: nextCursor, end: nextCursor, touched: true };
      requestAnimationFrame(() => {
        if (textareaRef.current) {
          textareaRef.current.focus();
          textareaRef.current.setSelectionRange(nextCursor, nextCursor);
        }
      });
    },
    [currentInitialText, currentSegId, currentSegment, currentText, updateSegmentText],
  );

  // 全域快捷鍵：J / K / ⌘↵ / ? 與雙層音訊播放控制
  useEffect(() => {
    const modalOpen = shortcutModalOpen || resultModalOpen;

    const triggerAudioShortcut = (code: string): boolean => {
      if (
        !hasPlayableAudio ||
        modalOpen ||
        !currentSegment ||
        !isClipPlayable ||
        isLoadingToken ||
        audioError
      ) {
        return false;
      }
      if (code === 'Space') {
        togglePlayPause();
        return true;
      }
      if (code === 'KeyR') {
        replaySegment();
        return true;
      }
      if (code === 'KeyB') {
        seekBackward(2);
        return true;
      }
      if (code === 'KeyL') {
        toggleLoop();
        return true;
      }
      return false;
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.key === 'Process') return;

      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        if (!modalOpen && !conflictDraft && currentSegment) {
          e.preventDefault();
          handleMarkDoneAndNext();
        }
        return;
      }

      // 編輯框內／任意焦點下以 Alt (macOS ⌥) + e.code 控制音訊，防止輸出衍生符號且不干擾 ⌘Space/⌃Space
      if (e.altKey && !e.metaKey && !e.ctrlKey) {
        if (triggerAudioShortcut(e.code)) {
          e.preventDefault();
        }
        return;
      }

      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (isEditableTarget(e.target)) return;

      if (e.key === '?') {
        e.preventDefault();
        setShortcutModalOpen((prev) => !prev);
        return;
      }

      if (modalOpen || segments.length === 0) return;

      if (triggerAudioShortcut(e.code)) {
        e.preventDefault();
        return;
      }

      if (e.key === 'j' || e.key === 'J') {
        e.preventDefault();
        const nextIdx = Math.min(segments.length - 1, Math.max(0, currentIndex) + 1);
        handleSelectSegment(String(segments[nextIdx].segment_id));
      } else if (e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        const prevIdx = Math.max(0, (currentIndex >= 0 ? currentIndex : 0) - 1);
        handleSelectSegment(String(segments[prevIdx].segment_id));
      } else if (e.key === '1' || e.key === '2' || e.key === '3') {
        if (!currentSegment) return;
        e.preventDefault();
        const engineIdx = Number(e.key) - 1;
        const engines = Object.entries(currentSegment.engine_texts ?? {});
        if (engines[engineIdx]) {
          const engineText = engines[engineIdx][1];
          if (typeof engineText === 'string') {
            updateSegmentText(currentSegId, currentInitialText, engineText);
          }
        }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    audioError,
    conflictDraft,
    currentIndex,
    currentInitialText,
    currentSegId,
    currentSegment,
    handleMarkDoneAndNext,
    handleSelectSegment,
    hasPlayableAudio,
    isClipPlayable,
    isLoadingToken,
    replaySegment,
    resultModalOpen,
    seekBackward,
    segments,
    shortcutModalOpen,
    toggleLoop,
    togglePlayPause,
    updateSegmentText,
  ]);

  const submitMutation = useMutation({
    mutationFn: (payload: Schemas['PutJobFinalRequest']) =>
      apiRequest<Schemas['PutJobFinalResponse']>(`/api/v1/jobs/${jobId}/final`, {
        method: 'PUT',
        body: payload,
      }),
    onSuccess: (data, variables) => {
      setSubmittedSnapshot(JSON.stringify(variables.segments ?? {}));
      clearReviewDraft(jobId);
      setLastSavedAt('');
      setFinalResult(data);
      setResultModalOpen(true);
      pushToast({ variant: 'success', title: '定稿已送出並更新詞庫' });
      void queryClient.invalidateQueries({ queryKey: ['job', jobId] });
      void queryClient.invalidateQueries({ queryKey: ['job-segments', jobId] });
      void queryClient.invalidateQueries({ queryKey: ['jobs'] });
      void queryClient.invalidateQueries({ queryKey: ['glossary'] });
    },
  });

  const handleSubmitFinal = () => {
    if (
      modifiedCount === 0 ||
      submitMutation.isPending ||
      conflictDraft ||
      alreadySubmitted ||
      submitBlockedReason
    ) {
      return;
    }
    submitMutation.mutate({ segments: changedSegments });
  };

  if (jobQuery.isLoading || segmentsQuery.isLoading) {
    return (
      <div className="p-8 flex items-center justify-center min-h-[400px]">
        <Spinner label="載入逐段審閱資料中…" />
      </div>
    );
  }

  if (segmentsQuery.isError) {
    return (
      <div className="p-6 max-w-2xl mx-auto">
        <EmptyState
          title="無法載入逐段資料"
          description={segmentsQuery.error.message}
          action={
            <div className="flex items-center gap-2">
              <Button variant="primary" onClick={() => void segmentsQuery.refetch()}>
                重試
              </Button>
              <Link
                to={`/studio/jobs/${jobId}`}
                className="h-8 px-3 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-base font-medium inline-flex items-center"
              >
                返回任務詳情
              </Link>
            </div>
          }
        />
      </div>
    );
  }

  return (
    <div className="h-screen flex flex-col min-w-0 bg-canvas">
      {/* 頁首列 */}
      <header className="h-12 shrink-0 bg-surface border-b border-border px-4 flex items-center justify-between gap-4">
        <div className="flex items-center gap-2.5 min-w-0">
          <Link
            to={`/studio/jobs/${jobId}`}
            aria-label="任務詳情"
            className="text-text-muted hover:text-text-main inline-flex items-center gap-1 text-ui-sm shrink-0"
          >
            <ArrowLeft className="w-4 h-4" aria-hidden="true" />
            <span aria-hidden="true">任務</span>
          </Link>
          <span className="text-border" aria-hidden="true">
            /
          </span>
          <h1 className="font-headline text-ui-title text-text-main truncate">
            {pageTitle}（逐段審閱與定稿）
          </h1>
          {job ? <StatusBadge status={job.job_status} /> : null}
          {job?.request_params?.local_only === true ? (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[4px] bg-success-soft text-success border border-success/30 text-ui-xs font-medium shrink-0">
              <span className="w-1.5 h-1.5 rounded-full bg-success" aria-hidden="true" />
              本機模式
            </span>
          ) : null}
        </div>

        <div className="flex items-center gap-3 shrink-0">
          <div
            data-testid="review-stats"
            className="flex items-center gap-3 text-ui-sm tabular-nums"
          >
            <span className="text-text-muted">
              已修改 <strong className="text-text-main font-semibold">{modifiedCount}</strong> 段
            </span>
            <span className="text-border" aria-hidden="true">
              |
            </span>
            <div className="flex items-center gap-2">
              <span className="text-text-muted">
                已完成 <strong className="text-text-main font-semibold">{doneCount}／{segments.length}</strong>
              </span>
              <div
                className="w-20 h-1.5 bg-canvas rounded-full overflow-hidden border border-border"
                aria-hidden="true"
              >
                <div
                  className="h-full bg-primary transition-[width]"
                  style={{ width: `${doneProgressPct}%` }}
                />
              </div>
            </div>
          </div>

          <Button
            variant="secondary"
            size="md"
            onClick={() => persistDraft(edits, doneIds, baseline)}
            title={lastSavedAt ? `上次儲存：${new Date(lastSavedAt).toLocaleTimeString('zh-TW', { hour12: false })}` : '暫存目前草稿'}
          >
            <Save className="w-4 h-4" aria-hidden="true" />
            <span>暫存草稿</span>
          </Button>

          <Button
            variant="primary"
            size="md"
            onClick={handleSubmitFinal}
            disabled={
              modifiedCount === 0 ||
              submitMutation.isPending ||
              Boolean(conflictDraft) ||
              alreadySubmitted ||
              Boolean(submitBlockedReason)
            }
            title={
              submitBlockedReason
                ? submitBlockedReason
                : modifiedCount === 0
                  ? '請先修改至少一個段落再送出定稿'
                  : conflictDraft
                    ? '請先解決草稿衝突'
                    : alreadySubmitted
                      ? '此內容已送出定稿；再次修改後才能重新送出'
                      : '將有改動的段落送出定稿'
            }
          >
            <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
            <span>{submitMutation.isPending ? '送出中…' : '送出定稿'}</span>
          </Button>
        </div>
      </header>

      {submitBlockedReason ? (
        <div
          role="note"
          className="shrink-0 px-4 py-2 bg-surface border-b border-border text-ui-sm text-text-muted"
        >
          {submitBlockedReason}
        </div>
      ) : null}

      {/* 草稿與伺服器衝突橫幅 */}
      {conflictDraft ? (
        <DraftConflictBanner onKeepDraft={handleKeepDraft} onUseServer={handleUseServer} />
      ) : null}

      {/* 三欄主工作區 */}
      {segments.length === 0 || !currentSegment ? (
        <div className="flex-1 p-8 flex items-center justify-center">
          <EmptyState
            title="尚無可審閱段落"
            description="此任務目前沒有段落資料。"
            action={
              <Link
                to={`/studio/jobs/${jobId}`}
                className="h-8 px-3 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-base font-medium inline-flex items-center"
              >
                返回任務詳情
              </Link>
            }
          />
        </div>
      ) : (
        <div className="flex-1 min-h-0 grid grid-cols-[260px_1fr_510px]">
          <SegmentListPanel
            segments={segments}
            selectedId={currentSegId}
            edits={edits}
            doneSet={doneSet}
            timingEngine={timingEngine}
            showSpeaker={showSpeaker}
            hasPlayableAudio={hasPlayableAudio}
            playingSegmentId={audioPlayer.isPlaying ? currentSegId : null}
            onSelect={handleSelectSegment}
            onToggleDone={handleToggleDone}
            onTogglePlaySegment={audioPlayer.selectAndPlay}
          />

          <SegmentEditorPanel
            segment={currentSegment}
            currentText={currentText}
            isModified={currentIsModified}
            isDone={doneSet.has(currentSegId)}
            hasNext={currentIndex >= 0 && currentIndex < segments.length - 1}
            showSpeaker={showSpeaker}
            hasPlayableAudio={hasPlayableAudio}
            audioPlayer={audioPlayer}
            textareaRef={textareaRef}
            onChangeText={(nextText) =>
              updateSegmentText(currentSegId, currentInitialText, nextText)
            }
            onRevert={() =>
              updateSegmentText(currentSegId, currentInitialText, currentInitialText)
            }
            onMarkDoneAndNext={handleMarkDoneAndNext}
            onSelectionChange={(start, end) => {
              selectionRangeRef.current = { start, end, touched: true };
            }}
          />

          <EngineDiffPanel
            segment={currentSegment}
            currentText={currentText}
            timingEngine={timingEngine}
            onReplaceAll={(engineText) =>
              updateSegmentText(currentSegId, currentInitialText, engineText)
            }
            onInsertSnippet={handleInsertSnippet}
          />
        </div>
      )}

      {/* 底部快捷鍵提示列 */}
      <footer className="min-h-8 shrink-0 bg-surface border-t border-border px-4 py-1 flex items-center justify-between gap-3 flex-wrap text-ui-xs text-text-muted">
        <div className="flex items-center gap-3.5 flex-wrap">
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              J
            </kbd>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              K
            </kbd>
            <span>上／下一段</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              ⌘↵
            </kbd>
            <span>標記完成並下一段</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              Space
            </kbd>
            <span>/</span>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              ⌥Space
            </kbd>
            <span>播／停</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              R
            </kbd>
            <span>/</span>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              ⌥R
            </kbd>
            <span>重播</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              B
            </kbd>
            <span>/</span>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              ⌥B
            </kbd>
            <span>-2s</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              L
            </kbd>
            <span>/</span>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              ⌥L
            </kbd>
            <span>循環</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              1
            </kbd>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              2
            </kbd>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              3
            </kbd>
            <span>帶入引擎原文</span>
          </span>
          <button
            type="button"
            onClick={() => setShortcutModalOpen(true)}
            className="inline-flex items-center gap-1 hover:text-text-main transition-colors"
          >
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-[10px] text-text-main">
              ?
            </kbd>
            <span>快捷鍵說明</span>
          </button>
        </div>
        <div className="tabular-nums">
          {lastSavedAt
            ? `自動儲存於 ${new Date(lastSavedAt).toLocaleTimeString('zh-TW', { hour12: false })}`
            : '尚未建立本機草稿'}
        </div>
      </footer>

      <ShortcutHelpModal
        open={shortcutModalOpen}
        onClose={() => setShortcutModalOpen(false)}
      />

      <FinalResultModal
        open={resultModalOpen}
        jobId={jobId}
        result={finalResult}
        onClose={() => setResultModalOpen(false)}
      />

      {/* 整場逐段審閱共用單一受控音訊元素 */}
      {hasPlayableAudio ? (
        <audio
          ref={audioPlayer.audioRef}
          src={audioPlayer.audioSrc ?? undefined}
          preload="metadata"
          className="hidden"
          {...audioPlayer.audioEventHandlers}
        />
      ) : null}
    </div>
  );
}
