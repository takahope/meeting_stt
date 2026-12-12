import { useParams } from 'react-router-dom';

export function OneClickMeetingPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <div className="p-8 max-w-[920px] mx-auto">
      <h1 className="text-page-title text-text-main">會議處理與結果</h1>
      <p className="text-ui-sm text-text-muted font-mono mt-1">{id}</p>
    </div>
  );
}
