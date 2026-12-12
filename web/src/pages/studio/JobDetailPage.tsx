import { useParams } from 'react-router-dom';

export function JobDetailPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <div className="p-6">
      <h1 className="text-page-title text-text-main">任務詳情</h1>
      <p className="text-ui-sm text-text-muted font-mono mt-1">{id}</p>
    </div>
  );
}
