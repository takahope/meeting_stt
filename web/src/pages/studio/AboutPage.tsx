import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight, FileText } from 'lucide-react';

const repo = 'https://github.com/takahope/meeting_stt';
type Notices = { version: string | null; files: { file: string; title: string }[] };

export function AboutPage() {
  const docs = useQuery<Notices>({
    queryKey: ['licenses'],
    queryFn: async () => {
      const response = await fetch('/licenses/index.json', {cache: 'no-store'});
      if (!response.ok) throw Error('無法讀取授權清單');
      return response.json();
    },
    retry: false,
  });
  const version = docs.data?.version;
  return (
    <main className="mx-auto max-w-3xl space-y-6 p-6 text-text-main">
      <h1 className="text-page-title font-semibold">關於與開源授權</h1>
      <section className="space-y-3 rounded-lg border border-border bg-surface p-5">
        <div className="flex items-center gap-3">
          <span aria-hidden className="rounded-lg bg-primary p-2 font-mono font-semibold text-on-primary">ST</span>
          <h2 className="text-xl font-semibold">MeetingSTT</h2>
          {docs.data && <span className="text-ui-xs text-text-muted">{version ? 'v' + version : '原始碼建置版'}</span>}
        </div>
        <p className="text-ui-sm">© 2026 takahope · MIT License</p>
        <p className="text-ui-sm text-text-muted">歡迎使用、修改及分享。散布時請保留著作權與授權聲明。第三方元件與模型各自適用原作者的條款。</p>
      </section>
      <section className="space-y-3">
        <h2 className="font-semibold">本機授權文件</h2>
        <p className="text-ui-sm text-text-muted">可離線閱讀，點選後在新分頁開啟。桌面版的系統匣使用 pystray（LGPL 3.0 或後續版本）。</p>
        {docs.isLoading && <p>正在讀取文件…</p>}
        {docs.isError && <p role="alert">授權文件無法載入，請確認已完成網頁建置。</p>}
        <div className="divide-y divide-border rounded-lg border border-border bg-surface">
          {docs.data?.files.map(({file,title}) => (
            <a key={file} className="flex items-center gap-3 px-4 py-3 text-ui-sm hover:bg-primary-soft"
              href={'/licenses/' + encodeURIComponent(file)} target="_blank" rel="noopener noreferrer">
              <FileText size={16} aria-hidden />{title}<ArrowUpRight size={15} className="ml-auto" aria-hidden />
            </a>
          ))}
        </div>
      </section>
      <section className="space-y-2 text-ui-sm">
        <h2 className="font-semibold">GitHub 專案資源（需連線）</h2>
        <p className="text-text-muted">發行版的第三方原始碼請下載同版本的 ThirdParty-Sources.zip 附件。</p>
        <div className="flex flex-wrap gap-5 text-primary">
          {[['專案首頁',''], ['版本與原始碼',version ? '/releases/tag/v' + encodeURIComponent(version) : '/releases'], ['問題回報','/issues']].map(([title,path]) =>
            <a key={title} href={repo + path} target="_blank" rel="noopener noreferrer" className="underline">{title}</a>)}
        </div>
      </section>
    </main>
  );
}
