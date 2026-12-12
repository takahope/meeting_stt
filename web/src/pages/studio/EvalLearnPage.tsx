import { useMutation, useQuery } from '@tanstack/react-query';
import { ArrowLeft, RefreshCw } from 'lucide-react';
import { useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { EvalResultsPanel } from '../../components/eval/EvalResultsPanel';
import { GroundTruthPanel } from '../../components/eval/GroundTruthPanel';
import { LearnReferencePanel } from '../../components/eval/LearnReferencePanel';
import { Button } from '../../components/ui/Button';
import { useToast } from '../../context/ToastContext';

export function EvalLearnPage() {
  const { id = '' } = useParams<{ id: string }>();
  const { pushToast } = useToast();

  const jobQuery = useQuery({
    queryKey: ['job', id],
    queryFn: () => apiRequest<Schemas['JobOut']>(`/api/v1/jobs/${encodeURIComponent(id)}`),
    enabled: Boolean(id),
  });

  const [referenceText, setReferenceText] = useState('');
  const [domain, setDomain] = useState('');
  const [termsOnly, setTermsOnly] = useState(false);

  const evalInFlightRef = useRef(false);
  const learnInFlightRef = useRef(false);

  const evalMutation = useMutation({
    mutationFn: (payload: Schemas['JobEvalRequest']) =>
      apiRequest<Schemas['JobEvalResponse']>(`/api/v1/jobs/${encodeURIComponent(id)}/eval`, {
        method: 'POST',
        body: payload,
      }),
    onSettled: () => {
      evalInFlightRef.current = false;
    },
  });

  const learnMutation = useMutation({
    mutationFn: (payload: Schemas['JobLearnReferenceRequest']) =>
      apiRequest<Schemas['JobLearnReferenceResponse']>(
        `/api/v1/jobs/${encodeURIComponent(id)}/learn-reference`,
        {
          method: 'POST',
          body: payload,
        },
      ),
    onSuccess: (data) => {
      pushToast({
        variant: 'success',
        title: '參考稿學習完成',
        description: `新增 ${data.added_aliases.length} 筆、自動升格 ${data.promoted.length} 筆、待確認 ${data.pending.length} 筆。`,
      });
    },
    onSettled: () => {
      learnInFlightRef.current = false;
    },
  });

  const trimmedReference = referenceText.trim();
  const canSubmit = Boolean(id) && trimmedReference.length > 0;
  const jobTitle = jobQuery.data?.title ?? null;
  const hasEvalResult = evalMutation.data != null;

  function handleRunEval() {
    if (!canSubmit || evalInFlightRef.current || evalMutation.isPending) return;
    evalInFlightRef.current = true;
    const trimmedDomain = domain.trim();
    const payload: Schemas['JobEvalRequest'] = {
      reference_text: trimmedReference,
      ...(trimmedDomain ? { domain: trimmedDomain } : {}),
    };
    evalMutation.mutate(payload);
  }

  function handleRunLearn() {
    if (!canSubmit || learnInFlightRef.current || learnMutation.isPending) return;
    learnInFlightRef.current = true;
    const trimmedDomain = domain.trim();
    const payload: Schemas['JobLearnReferenceRequest'] = {
      reference_text: trimmedReference,
      terms_only: termsOnly,
      ...(trimmedDomain ? { domain: trimmedDomain } : {}),
    };
    learnMutation.mutate(payload);
  }

  return (
    <div className="min-h-screen flex flex-col bg-canvas">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-2.5 min-w-0">
          <Link
            to={`/studio/jobs/${encodeURIComponent(id)}`}
            className="text-text-muted hover:text-text-main inline-flex items-center gap-1.5 text-ui-sm shrink-0"
          >
            <ArrowLeft className="w-4 h-4" aria-hidden="true" />
            <span className="font-mono truncate max-w-[200px]">{jobTitle ?? id}</span>
          </Link>
          <span className="text-border" aria-hidden="true">
            /
          </span>
          <h1 className="font-headline text-page-title text-text-main truncate">
            正確稿量測與學習
          </h1>
        </div>

        <Button
          variant="secondary"
          size="md"
          disabled={!hasEvalResult || evalMutation.isPending}
          onClick={handleRunEval}
          aria-label="重新計算量測"
        >
          <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
          <span>重新計算量測</span>
        </Button>
      </header>

      <div className="flex-1 min-h-0 grid grid-cols-[440px_1fr]">
        <GroundTruthPanel
          referenceText={referenceText}
          onReferenceTextChange={setReferenceText}
          domain={domain}
          onDomainChange={setDomain}
          onRunEval={handleRunEval}
          isEvalPending={evalMutation.isPending}
        />

        <div className="bg-canvas flex flex-col min-h-0 p-5 gap-4 overflow-y-auto">
          <EvalResultsPanel
            result={evalMutation.data ?? null}
            isPending={evalMutation.isPending}
          />

          <LearnReferencePanel
            termsOnly={termsOnly}
            onTermsOnlyChange={setTermsOnly}
            onRunLearn={handleRunLearn}
            isPending={learnMutation.isPending}
            canSubmit={canSubmit}
            result={learnMutation.data ?? null}
          />
        </div>
      </div>
    </div>
  );
}
