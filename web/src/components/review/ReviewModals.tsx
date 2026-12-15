import { AlertTriangle, ArrowRight, CheckCircle2, ExternalLink } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';

export function ShortcutHelpModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const shortcuts: Array<{ keys: string[]; altKeys?: string[]; desc: string }> = [
    { keys: ['J'], desc: '切換到下一段（焦點不在輸入框時）' },
    { keys: ['K'], desc: '切換到上一段（焦點不在輸入框時）' },
    { keys: ['⌘', '↵'], desc: '標記目前段落為已完成並跳到下一段（編輯框內亦有效）' },
    { keys: ['Space'], altKeys: ['⌥', 'Space'], desc: '播放／暫停目前段落錄音（框外單鍵／編輯框內 ⌥）' },
    { keys: ['R'], altKeys: ['⌥', 'R'], desc: '從段首重播目前段落（框外單鍵／編輯框內 ⌥）' },
    { keys: ['B'], altKeys: ['⌥', 'B'], desc: '倒退 2 秒（框外單鍵／編輯框內 ⌥）' },
    { keys: ['L'], altKeys: ['⌥', 'L'], desc: '切換單段循環播放（框外單鍵／編輯框內 ⌥）' },
    { keys: ['1', '2', '3'], desc: '將對應引擎原文帶入定稿區（焦點不在輸入框時）' },
    { keys: ['?'], desc: '開啟或關閉快捷鍵說明（焦點不在輸入框時）' },
  ];

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="快捷鍵說明"
      maxWidthClass="max-w-lg"
      footer={
        <Button variant="primary" size="sm" onClick={onClose}>
          關閉
        </Button>
      }
    >
      <div className="flex flex-col divide-y divide-border">
        {shortcuts.map((item) => (
          <div
            key={item.desc}
            className="py-2.5 flex items-center justify-between gap-4 text-ui-base"
          >
            <span className="text-text-main">{item.desc}</span>
            <span className="inline-flex items-center gap-1 shrink-0">
              {item.keys.map((keyLabel) => (
                <kbd
                  key={keyLabel}
                  className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-ui-xs text-text-main"
                >
                  {keyLabel}
                </kbd>
              ))}
              {item.altKeys ? (
                <>
                  <span className="text-text-muted text-ui-xs px-0.5">/</span>
                  {item.altKeys.map((keyLabel, idx) => (
                    <kbd
                      key={`alt-${keyLabel}-${idx}`}
                      className="px-1.5 py-0.5 bg-canvas border border-border rounded-[4px] font-mono text-ui-xs text-text-main"
                    >
                      {keyLabel}
                    </kbd>
                  ))}
                </>
              ) : null}
            </span>
          </div>
        ))}
      </div>
    </Modal>
  );
}

const RE_EXPORT_LABELS: Record<string, string> = {
  transcript: '逐字稿 (_transcript.md)',
  srt: '字幕 (.srt)',
  transcript_docx: 'Word 文件 (.docx)',
};

export function FinalResultModal({
  open,
  jobId,
  result,
  onClose,
}: {
  open: boolean;
  jobId: string;
  result: Schemas['PutJobFinalResponse'] | null;
  onClose: () => void;
}) {
  if (!result) return null;
  const reExported = result.re_exported_kinds ?? [];
  const warnings = result.warnings ?? [];

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="定稿已送出並完成學習"
      maxWidthClass="max-w-2xl"
      footer={
        <>
          <Link
            to={`/studio/jobs/${jobId}`}
            className="h-8 px-3 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-base font-medium inline-flex items-center gap-1.5 transition-colors"
          >
            返回任務詳情
          </Link>
          <Link
            to="/studio/glossary?tab=pending"
            className="h-8 px-3 rounded-md bg-primary hover:bg-primary-hover text-on-primary text-ui-base font-medium inline-flex items-center gap-1.5 transition-colors"
          >
            <span>前往詞庫待審別名</span>
            <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
          </Link>
          <Button variant="secondary" onClick={onClose}>
            繼續檢視
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <div className="flex items-start gap-2.5 p-3 rounded-md bg-success-soft border border-success/30 text-success">
          <CheckCircle2 className="w-4 h-4 mt-0.5 shrink-0" aria-hidden="true" />
          <div className="text-ui-sm">
            <p className="font-medium text-text-main">已完成人工定稿寫回與軌道 B 詞庫學習</p>
            <p className="text-text-muted mt-0.5 font-mono text-ui-xs break-all">
              {result.transcript_path}
            </p>
          </div>
        </div>

        {/* 重新匯出產物 */}
        <div>
          <h2 className="text-ui-sm font-semibold text-text-main mb-1.5">已重新匯出產物</h2>
          {reExported.length === 0 ? (
            <p className="text-ui-sm text-text-muted">無重新匯出檔案</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {reExported.map((kind) => (
                <Badge key={kind} tone="success">
                  {RE_EXPORT_LABELS[kind] ? `${RE_EXPORT_LABELS[kind]} (${kind})` : kind}
                </Badge>
              ))}
            </div>
          )}
        </div>

        {/* 警告訊息 */}
        {warnings.length > 0 ? (
          <div
            role="alert"
            className="p-3 rounded-md bg-amber-bg/60 border border-amber-line/50 text-amber-text flex flex-col gap-1"
          >
            <div className="flex items-center gap-1.5 font-medium text-ui-sm">
              <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>匯出注意事項</span>
            </div>
            <ul className="list-disc list-inside text-ui-sm space-y-0.5">
              {warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          </div>
        ) : null}

        {/* 新增別名 */}
        <div>
          <h2 className="text-ui-sm font-semibold text-text-main mb-1.5">
            新增或更新誤聽別名（{result.added_aliases.length}）
          </h2>
          {result.added_aliases.length === 0 ? (
            <p className="text-ui-sm text-text-muted">本次修改未產生新的誤聽別名。</p>
          ) : (
            <div className="rounded-md border border-border divide-y divide-border bg-surface">
              {result.added_aliases.map((item, idx) => (
                <div
                  key={`${item.term_id}-${item.alias_text}-${idx}`}
                  className="px-3 py-2 flex items-center justify-between gap-2 text-ui-sm"
                >
                  <div className="flex items-center gap-2 min-w-0 flex-wrap">
                    <span className="font-mono text-text-muted line-through">
                      {item.alias_text}
                    </span>
                    <ArrowRight className="w-3.5 h-3.5 text-text-muted shrink-0" aria-hidden="true" />
                    <span className="font-medium text-text-main">{item.canonical_term}</span>
                    {item.is_new_term ? <Badge tone="primary">新詞條</Badge> : null}
                  </div>
                  <Badge tone="neutral">{item.action}</Badge>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* 新標準詞 */}
        <div>
          <h2 className="text-ui-sm font-semibold text-text-main mb-1.5">
            新增標準詞（{result.new_terms.length}）
          </h2>
          {result.new_terms.length === 0 ? (
            <p className="text-ui-sm text-text-muted">無新增標準詞</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {result.new_terms.map((term) => (
                <Badge key={term} tone="primary">
                  {term}
                </Badge>
              ))}
            </div>
          )}
        </div>

        {/* 略過項目 */}
        <div>
          <h2 className="text-ui-sm font-semibold text-text-main mb-1.5">
            略過的修改（{result.skipped.length}）
          </h2>
          {result.skipped.length === 0 ? (
            <p className="text-ui-sm text-text-muted">無略過項目</p>
          ) : (
            <div className="rounded-md border border-border divide-y divide-border bg-surface">
              {result.skipped.map((item, idx) => (
                <div
                  key={`${item.wrong_span}-${item.corrected_span}-${idx}`}
                  className="px-3 py-2 flex items-center justify-between gap-2 text-ui-sm"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-mono text-text-muted">{item.wrong_span}</span>
                    <ArrowRight className="w-3.5 h-3.5 text-text-muted shrink-0" aria-hidden="true" />
                    <span className="font-mono text-text-main">{item.corrected_span}</span>
                  </div>
                  <span className="text-ui-xs text-text-muted shrink-0">{item.reason}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}

export function DraftConflictBanner({
  onKeepDraft,
  onUseServer,
}: {
  onKeepDraft: () => void;
  onUseServer: () => void;
}) {
  return (
    <div
      role="alert"
      className="px-4 py-2.5 bg-amber-bg border-b border-amber-line text-amber-text flex items-center justify-between gap-4 flex-wrap shrink-0"
    >
      <div className="flex items-center gap-2 text-ui-sm font-medium">
        <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden="true" />
        <span>
          偵測到草稿衝突：伺服器的校正稿內容已更新，與本機草稿載入基準不同，請選擇處理方式。
        </span>
      </div>
      <div className="flex items-center gap-2 shrink-0">
        <Button variant="secondary" size="sm" onClick={onKeepDraft}>
          保留草稿
        </Button>
        <Button variant="primary" size="sm" onClick={onUseServer}>
          採用伺服器新版
        </Button>
      </div>
    </div>
  );
}
