import { AlertTriangle, CheckCircle2, Play, RefreshCw, Save, ShieldCheck } from 'lucide-react';
import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { ApiError } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { Badge, type BadgeTone } from '../ui/Badge';
import { Button } from '../ui/Button';
import { EmptyState } from '../ui/EmptyState';
import { Spinner } from '../ui/Spinner';
import {
  TEST_MATCH_LANGUAGE_OPTIONS,
  VOICEPRINT_AUDIO_ACCEPT,
  formatVoiceprintModelLabel,
  hasSupportedVoiceprintAudioExtension,
  useRecomputeVoiceprintsMutation,
  useTestVoiceprintMatchMutation,
  useUpdateVoiceprintSettingsMutation,
  useVoiceprintSettingsQuery,
  validateMarginValue,
  validateThresholdValue,
  type RecomputeVoiceprintsResponse,
  type VoiceprintTestMatchResponse,
} from './api';

const TEST_STATUS_META: Record<string, { label: string; tone: BadgeTone }> = {
  auto_matched: { label: '高信心自動識別', tone: 'success' },
  unknown_low_confidence: { label: '相似度低於門檻', tone: 'warning' },
  unknown_ambiguous_margin: { label: '候選差距過小', tone: 'warning' },
  unknown_japanese_unverified: { label: '日文未通過驗證', tone: 'danger' },
  unknown_no_profiles: { label: '名冊尚無可用原型', tone: 'neutral' },
  unknown_insufficient_speech: { label: '有效語音過短', tone: 'warning' },
};

export function VoiceprintSettingsTab() {
  const { pushToast } = useToast();
  const settingsQuery = useVoiceprintSettingsQuery();
  const updateSettingsMutation = useUpdateVoiceprintSettingsMutation();
  const testMatchMutation = useTestVoiceprintMatchMutation();
  const recomputeMutation = useRecomputeVoiceprintsMutation();

  // [voiceprint] 設定表單狀態
  const [enabled, setEnabled] = useState(true);
  const [campThreshold, setCampThreshold] = useState('0.65');
  const [campMargin, setCampMargin] = useState('0.08');
  const [pyThreshold, setPyThreshold] = useState('0.65');
  const [pyMargin, setPyMargin] = useState('0.08');
  const [jaVerified, setJaVerified] = useState(false);
  const [settingsError, setSettingsError] = useState<string | null>(null);

  // 單檔快速比對測試狀態
  const testFileInputId = useId();
  const testLangId = useId();
  const testFileRef = useRef<HTMLInputElement | null>(null);
  const [testFile, setTestFile] = useState<File | null>(null);
  const [testLang, setTestLang] = useState<string>('zh');
  const [testError, setTestError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<VoiceprintTestMatchResponse | null>(null);

  // 重算結果
  const [recomputeResult, setRecomputeResult] = useState<RecomputeVoiceprintsResponse | null>(null);

  useEffect(() => {
    const s = settingsQuery.data;
    if (!s) return;
    setEnabled(s.enabled);
    setCampThreshold(String(s.campplus_threshold));
    setCampMargin(String(s.campplus_margin));
    setPyThreshold(String(s.pyannote_threshold));
    setPyMargin(String(s.pyannote_margin));
    setJaVerified(s.ja_verified);
    setSettingsError(null);
  }, [settingsQuery.data]);

  async function handleSettingsSubmit(e: FormEvent) {
    e.preventDefault();
    if (updateSettingsMutation.isPending) return;

    const checks = [
      validateThresholdValue(campThreshold, 'CAM++ 相似度門檻'),
      validateMarginValue(campMargin, 'CAM++ 差距 Margin'),
      validateThresholdValue(pyThreshold, 'pyannote 相似度門檻'),
      validateMarginValue(pyMargin, 'pyannote 差距 Margin'),
    ] as const;

    for (const check of checks) {
      if (!check.valid) {
        setSettingsError(check.error);
        return;
      }
    }

    setSettingsError(null);
    try {
      await updateSettingsMutation.mutateAsync({
        enabled,
        campplus_threshold: (checks[0] as { valid: true; value: number }).value,
        campplus_margin: (checks[1] as { valid: true; value: number }).value,
        pyannote_threshold: (checks[2] as { valid: true; value: number }).value,
        pyannote_margin: (checks[3] as { valid: true; value: number }).value,
        ja_verified: jaVerified,
      });
      pushToast({ variant: 'success', title: '聲紋設定已儲存' });
    } catch (err) {
      if (err instanceof ApiError) {
        setSettingsError(err.detail);
      } else {
        setSettingsError('儲存聲紋設定失敗，請稍後再試');
      }
    }
  }

  async function handleTestMatchSubmit(e: FormEvent) {
    e.preventDefault();
    if (testMatchMutation.isPending) return;

    if (!testFile) {
      setTestError('請先選擇要測試的語音檔案');
      return;
    }
    if (!hasSupportedVoiceprintAudioExtension(testFile.name)) {
      setTestError('不支援的音訊格式，請選擇 m4a、mp3、wav、mp4 等常見音訊／視訊檔');
      return;
    }

    setTestError(null);
    try {
      const res = await testMatchMutation.mutateAsync({
        audio: testFile,
        language: testLang,
      });
      setTestResult(res);
    } catch (err) {
      if (err instanceof ApiError) {
        setTestError(err.detail);
      } else {
        setTestError('聲紋快速比對失敗，請稍後再試');
      }
    }
  }

  async function handleRecompute() {
    if (recomputeMutation.isPending) return;
    const res = await recomputeMutation.mutateAsync();
    setRecomputeResult(res);
    pushToast({
      variant: res.failed_samples > 0 ? 'info' : 'success',
      title: `重算完成：${res.recomputed_samples}/${res.total_samples} 筆樣本、${res.total_prototypes} 個原型`,
    });
  }

  if (settingsQuery.isPending) {
    return (
      <div className="py-10 flex justify-center">
        <Spinner label="載入聲紋設定中…" />
      </div>
    );
  }

  if (settingsQuery.isError) {
    return (
      <EmptyState
        title="無法載入聲紋設定"
        description={
          settingsQuery.error instanceof Error ? settingsQuery.error.message : '發生未知錯誤'
        }
        action={
          <Button variant="secondary" onClick={() => void settingsQuery.refetch()}>
            重新嘗試
          </Button>
        }
      />
    );
  }

  const testStatusMeta = testResult
    ? TEST_STATUS_META[testResult.status] ?? { label: testResult.status, tone: 'neutral' as const }
    : null;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 items-start">
      {/* 左欄：[voiceprint] 全域參數與日文驗證閘門 */}
      <form
        noValidate
        onSubmit={(e) => void handleSettingsSubmit(e)}
        className="rounded-md bg-surface border border-border p-4 flex flex-col gap-4"
        aria-label="聲紋比對設定"
      >
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-ui-md font-semibold text-text-main">比對門檻與日文閘門設定</h2>
          <Button
            type="submit"
            variant="primary"
            size="sm"
            disabled={updateSettingsMutation.isPending}
          >
            <Save className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{updateSettingsMutation.isPending ? '儲存中…' : '儲存聲紋設定'}</span>
          </Button>
        </div>

        {settingsError ? (
          <div
            role="alert"
            className="rounded-md border border-danger/60 bg-danger-soft px-3.5 py-2 text-ui-xs text-danger"
          >
            {settingsError}
          </div>
        ) : null}

        <label className="flex items-center justify-between py-1.5 cursor-pointer border-b border-border pb-3">
          <div className="flex flex-col gap-0.5">
            <span className="text-ui-sm font-medium text-text-main">啟用自動聲紋辨識</span>
            <span className="text-ui-xs text-text-muted">
              轉錄完成說話者辨識後，自動對照名冊預填高信心人名（與流程設定同步）。
            </span>
          </div>
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
            className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4 shrink-0"
          />
        </label>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">
              CAM++ 相似度門檻（(0, 1]）
            </span>
            <input
              type="number"
              step="0.01"
              value={campThreshold}
              onChange={(e) => {
                setCampThreshold(e.target.value);
                setSettingsError(null);
              }}
              className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">
              CAM++ 差距 Margin（[0, 1]）
            </span>
            <input
              type="number"
              step="0.01"
              value={campMargin}
              onChange={(e) => {
                setCampMargin(e.target.value);
                setSettingsError(null);
              }}
              className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">
              pyannote 相似度門檻（(0, 1]）
            </span>
            <input
              type="number"
              step="0.01"
              value={pyThreshold}
              onChange={(e) => {
                setPyThreshold(e.target.value);
                setSettingsError(null);
              }}
              className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">
              pyannote 差距 Margin（[0, 1]）
            </span>
            <input
              type="number"
              step="0.01"
              value={pyMargin}
              onChange={(e) => {
                setPyMargin(e.target.value);
                setSettingsError(null);
              }}
              className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </label>
        </div>

        <div className="pt-3 border-t border-border flex flex-col gap-2.5">
          <label className="flex items-center justify-between cursor-pointer">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-primary-accent shrink-0" aria-hidden="true" />
              <span className="text-ui-sm font-medium text-text-main">
                日文聲紋驗證通過（ja_verified）
              </span>
            </div>
            <input
              type="checkbox"
              checked={jaVerified}
              onChange={(e) => setJaVerified(e.target.checked)}
              className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4 shrink-0"
            />
          </label>

          {!jaVerified ? (
            <div className="rounded-md bg-amber-bg border border-amber-line/40 px-3 py-2 text-ui-xs text-amber-text flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>
                日文聲紋尚未通過驗證：目前轉錄語言為日文（ja）的說話者將一律保留未知並等待人工確認。建議先於右側上傳日文語音實測準確度後再解鎖此開關。
              </span>
            </div>
          ) : (
            <div className="rounded-md bg-success-soft border border-success/30 px-3 py-2 text-ui-xs text-success flex items-start gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>已解鎖日文自動聲紋辨識：達門檻與 Margin 條件之日文說話者將自動預填顯示名稱。</span>
            </div>
          )}
        </div>
      </form>

      {/* 右欄：單檔快速比對測試 + 一鍵重算全部向量與原型 */}
      <div className="flex flex-col gap-5">
        <form
          noValidate
          onSubmit={(e) => void handleTestMatchSubmit(e)}
          className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
          aria-label="單檔快速比對測試"
        >
          <div className="flex items-center gap-2">
            <Play className="w-4 h-4 text-primary-accent" aria-hidden="true" />
            <h2 className="text-ui-md font-semibold text-text-main">單檔快速比對測試</h2>
          </div>
          <p className="text-ui-xs text-text-muted">
            上傳單人語音檔並指定模擬會議語言，依目前生效門檻與日文閘門執行試算（絕不寫入聲紋資料庫）。
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <label htmlFor={testFileInputId} className="sm:col-span-2 flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">測試語音檔案</span>
              <input
                ref={testFileRef}
                id={testFileInputId}
                type="file"
                accept={VOICEPRINT_AUDIO_ACCEPT}
                onChange={(e) => {
                  setTestFile(e.target.files?.[0] ?? null);
                  setTestError(null);
                }}
                className="text-ui-xs text-text-main file:mr-2 file:py-1 file:px-2.5 file:rounded file:border file:border-border file:bg-surface-elevated file:text-text-main file:text-ui-xs cursor-pointer"
              />
            </label>

            <label htmlFor={testLangId} className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">模擬會議語言</span>
              <select
                id={testLangId}
                value={testLang}
                onChange={(e) => setTestLang(e.target.value)}
                className="h-8 px-2 rounded-md bg-canvas border border-border text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                {TEST_MATCH_LANGUAGE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {testError ? (
            <div role="alert" className="text-ui-xs text-danger">
              {testError}
            </div>
          ) : null}

          <div className="flex justify-end">
            <Button type="submit" variant="primary" size="sm" disabled={testMatchMutation.isPending}>
              <Play className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{testMatchMutation.isPending ? '比對中…' : '執行快速比對'}</span>
            </Button>
          </div>

          {testResult && testStatusMeta ? (
            <div
              data-testid="voiceprint-test-match-result"
              className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-2.5"
            >
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div className="flex items-center gap-2 flex-wrap">
                  <Badge tone={testStatusMeta.tone} dot>
                    {testStatusMeta.label}
                  </Badge>
                  {testResult.matched_display_name ? (
                    <span className="text-ui-sm font-semibold text-text-main">
                      {testResult.matched_display_name}
                    </span>
                  ) : null}
                </div>
                <span className="font-mono text-ui-xs text-text-muted tabular-nums">
                  有效語音 {testResult.duration_sec.toFixed(1)} 秒
                </span>
              </div>

              {testResult.reason && testResult.reason !== testStatusMeta.label ? (
                <p className="text-ui-xs text-text-muted">{testResult.reason}</p>
              ) : null}

              <div className="flex items-center gap-4 text-ui-xs font-mono text-text-main tabular-nums flex-wrap">
                {testResult.embedding_model ? (
                  <span>模型：{formatVoiceprintModelLabel(testResult.embedding_model)}</span>
                ) : null}
                {testResult.score != null ? (
                  <span>Top-1 分數：{testResult.score.toFixed(3)}</span>
                ) : null}
                {testResult.margin != null ? (
                  <span>Margin：{testResult.margin.toFixed(3)}</span>
                ) : null}
              </div>

              {(testResult.candidates ?? []).length > 0 ? (
                <div className="border-t border-border pt-2 flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">候選人物分數排行</span>
                  <ul className="flex flex-col gap-1">
                    {testResult.candidates!.map((cand, idx) => (
                      <li
                        key={`${cand.profile_id}-${cand.embedding_model}-${idx}`}
                        className="flex items-center justify-between text-ui-xs px-2 py-1 rounded bg-surface"
                      >
                        <span className="font-medium text-text-main">{cand.display_name}</span>
                        <span className="font-mono text-text-muted tabular-nums">
                          {formatVoiceprintModelLabel(cand.embedding_model)} ·{' '}
                          <strong className="text-text-main">{cand.score.toFixed(3)}</strong>
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              <p className="text-ui-xs text-text-muted border-t border-border pt-2">
                單檔音訊僅評估 CAM++ 共用模型；pyannote 原生向量僅於完整說話者辨識管線中抽取。
              </p>
            </div>
          ) : null}
        </form>

        <section
          className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
          aria-label="重建聲紋向量與原型"
        >
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div>
              <h2 className="text-ui-md font-semibold text-text-main">重算聲紋向量與原型</h2>
              <p className="text-ui-xs text-text-muted mt-0.5">
                當聲紋模型更新後，可依磁碟保留的乾淨樣本重新計算向量與各人物比對原型。
              </p>
            </div>
            <Button
              variant="secondary"
              size="sm"
              disabled={recomputeMutation.isPending}
              onClick={() => void handleRecompute()}
            >
              <RefreshCw
                className={`w-3.5 h-3.5 ${recomputeMutation.isPending ? 'animate-spin' : ''}`}
                aria-hidden="true"
              />
              <span>
                {recomputeMutation.isPending ? '重算中…' : '一鍵重算全部向量與原型'}
              </span>
            </Button>
          </div>

          {recomputeResult ? (
            <div
              data-testid="voiceprint-recompute-result"
              className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-1.5 text-ui-xs"
            >
              <div className="flex items-center gap-3 flex-wrap font-mono text-text-main tabular-nums">
                <span>模型：{formatVoiceprintModelLabel(recomputeResult.embedding_model)}</span>
                <span>
                  成功樣本：{recomputeResult.recomputed_samples} / {recomputeResult.total_samples}
                </span>
                <span>失敗：{recomputeResult.failed_samples}</span>
                <span>建立 {recomputeResult.total_prototypes} 個原型</span>
              </div>
              {(recomputeResult.errors ?? []).length > 0 ? (
                <ul className="text-danger list-disc pl-4">
                  {recomputeResult.errors!.map((err, i) => (
                    <li key={i}>{err}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </section>
      </div>
    </div>
  );
}
