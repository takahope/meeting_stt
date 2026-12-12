import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';

// 會議總結、逐字稿預覽共用的 Markdown 呈現（含 GFM 表格；LLM 產出的總結常有待辦表格）
export const MARKDOWN_COMPONENTS: Components = {
  h1: ({ children }) => <h3 className="text-ui-title text-text-main mt-3 mb-1.5">{children}</h3>,
  h2: ({ children }) => (
    <h3 className="text-ui-md font-semibold text-primary-accent mt-3 mb-1.5">{children}</h3>
  ),
  h3: ({ children }) => (
    <h4 className="text-ui-sm font-semibold text-primary-accent mt-2.5 mb-1">{children}</h4>
  ),
  p: ({ children }) => <p className="text-ui-base text-text-main leading-relaxed mb-2">{children}</p>,
  ul: ({ children }) => (
    <ul className="list-disc list-inside text-ui-base text-text-main space-y-1 mb-2">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="list-decimal list-inside text-ui-base text-text-main space-y-1 mb-2">{children}</ol>
  ),
  li: ({ children }) => <li className="leading-relaxed">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold text-text-main">{children}</strong>,
  blockquote: ({ children }) => (
    <blockquote className="border-l-2 border-primary-accent pl-3 text-text-muted italic my-2">
      {children}
    </blockquote>
  ),
  code: ({ children }) => (
    <code className="font-mono text-mono-sm px-1 py-0.5 rounded bg-canvas border border-border">
      {children}
    </code>
  ),
  table: ({ children }) => (
    <div className="my-2 overflow-x-auto rounded-md border border-border">
      <table className="w-full text-ui-sm text-left border-collapse">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-canvas text-text-muted">{children}</thead>,
  th: ({ children }) => (
    <th className="px-3 py-2 font-medium border-b border-border">{children}</th>
  ),
  td: ({ children }) => (
    <td className="px-3 py-2 border-b border-border text-text-main align-top">{children}</td>
  ),
  a: ({ href, children }) => (
    <a
      href={href}
      rel="noopener noreferrer"
      className="text-primary-accent underline hover:opacity-80"
    >
      {children}
    </a>
  ),
};

export function MarkdownContent({ children }: { children: string }) {
  return (
    <Markdown remarkPlugins={[remarkGfm]} components={MARKDOWN_COMPONENTS}>
      {children}
    </Markdown>
  );
}
