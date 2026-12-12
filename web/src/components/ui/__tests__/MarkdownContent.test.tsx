import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MarkdownContent } from '../MarkdownContent';

describe('MarkdownContent', () => {
  it('以 GFM 渲染會議總結中的表格（不可顯示為原始 | 文字）', () => {
    const md = ['## 待辦事項', '', '| 項目 | 負責人 |', '|---|---|', '| 更新白名單 | 林工程師 |', ''].join(
      '\n',
    );
    render(<MarkdownContent>{md}</MarkdownContent>);
    const table = screen.getByRole('table');
    expect(within(table).getByRole('columnheader', { name: '負責人' })).toBeInTheDocument();
    expect(within(table).getByRole('cell', { name: '更新白名單' })).toBeInTheDocument();
    expect(screen.queryByText(/\|---\|/)).not.toBeInTheDocument();
  });

  it('外部連結不在新分頁外開且帶 noopener', () => {
    render(<MarkdownContent>{'[說明](http://127.0.0.1:8765/docs)'}</MarkdownContent>);
    expect(screen.getByRole('link', { name: '說明' })).toHaveAttribute('rel', 'noopener noreferrer');
  });
});
