import { Captions, FileText, GitCompareArrows, ScrollText } from 'lucide-react';

const ARTIFACT_ITEMS = [
  { kind: 'srt', label: '字幕', Icon: Captions },
  { kind: 'transcript', label: '逐字稿', Icon: FileText },
  { kind: 'summary', label: '會議總結', Icon: ScrollText },
  { kind: 'ensemble_report', label: '引擎比對', Icon: GitCompareArrows },
] as const;

export function ArtifactIcons({
  availableFiles = [],
  jobStatus,
}: {
  availableFiles?: string[];
  jobStatus: string;
}) {
  const availableSet = new Set(availableFiles);
  const activeTone = jobStatus === 'human_reviewed' ? 'text-success' : 'text-primary-accent';

  return (
    <div className="inline-flex items-center gap-2" aria-label="可用產物">
      {ARTIFACT_ITEMS.map(({ kind, label, Icon }) => {
        const available = availableSet.has(kind);
        const title = available ? `${label}（可檢視）` : `${label}尚未產出`;
        return (
          <span
            key={kind}
            title={title}
            aria-label={title}
            data-artifact={kind}
            data-available={available ? 'true' : 'false'}
            className={`inline-flex items-center ${available ? activeTone : 'text-text-muted/30'}`}
          >
            <Icon className="w-4 h-4" aria-hidden="true" />
          </span>
        );
      })}
    </div>
  );
}
