import { spawn, type ChildProcess } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';

const CURRENT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(CURRENT_DIR, '../..');
const FIXTURE_PATH = path.resolve(CURRENT_DIR, './fixtures/sample_asr_fixture.json');
const MEETING_BIN = path.join(REPO_ROOT, '.venv/bin/meeting');

function getFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      if (addr && typeof addr === 'object') {
        const port = addr.port;
        srv.close(() => resolve(port));
      } else {
        srv.close(() => reject(new Error('無法取得可用埠號')));
      }
    });
  });
}

function writeSilentWav(destPath: string): void {
  const sampleRate = 16000;
  const numSamples = 3200; // 0.2s
  const dataSize = numSamples * 2;
  const buf = Buffer.alloc(44 + dataSize);
  buf.write('RIFF', 0);
  buf.writeUInt32LE(36 + dataSize, 4);
  buf.write('WAVE', 8);
  buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20); // PCM
  buf.writeUInt16LE(1, 22); // mono
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write('data', 36);
  buf.writeUInt32LE(dataSize, 40);
  fs.writeFileSync(destPath, buf);
}

async function waitForHealth(baseUrl: string, stderrLogs: string[]): Promise<void> {
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    try {
      const resp = await fetch(`${baseUrl}/health`);
      if (resp.ok) return;
    } catch {
      // 尚未就緒，繼續等待
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`meeting serve 未能在時限內啟動：\n${stderrLogs.join('')}`);
}

test.describe('Playwright E2E 冒煙測試（打真實 meeting serve）', () => {
  let tmpDir = '';
  let baseUrl = '';
  let serverProc: ChildProcess | null = null;
  let wavPath = '';
  const stderrLogs: string[] = [];

  test.beforeAll(async () => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'meeting-e2e-'));
    const port = await getFreePort();
    baseUrl = `http://127.0.0.1:${port}`;

    const configPath = path.join(tmpDir, 'config.toml');
    fs.writeFileSync(
      configPath,
      [
        'privacy = "local-only"',
        '',
        '[pipeline]',
        'no_correction = true',
        'no_summary = true',
        'docx = false',
        '',
      ].join('\n'),
      'utf-8',
    );

    wavPath = path.join(tmpDir, 'e2e_silent.wav');
    writeSilentWav(wavPath);

    const jobsDir = path.join(tmpDir, 'jobs');
    fs.mkdirSync(jobsDir, { recursive: true });

    serverProc = spawn(
      MEETING_BIN,
      [
        'serve',
        '--host',
        '127.0.0.1',
        '--port',
        String(port),
        '--glossary-url',
        `sqlite:///${path.join(tmpDir, 'glossary.db')}`,
        '--jobs-db',
        `sqlite:///${path.join(tmpDir, 'jobs.db')}`,
        '--config',
        configPath,
        '--jobs-base-dir',
        jobsDir,
      ],
      {
        cwd: REPO_ROOT,
        env: {
          ...process.env,
          MEETING_E2E_FAKE_TRANSCRIBE: FIXTURE_PATH,
          // 隔離 secrets，避免 E2E 讀寫使用者真實的 ~/.config/meeting-stt/secrets.toml
          MEETING_SECRETS_PATH: path.join(tmpDir, 'secrets.toml'),
        },
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    );

    serverProc.stderr?.on('data', (chunk) => {
      stderrLogs.push(String(chunk));
    });

    await waitForHealth(baseUrl, stderrLogs);
  });

  test.afterAll(async () => {
    if (serverProc && serverProc.exitCode === null) {
      serverProc.kill('SIGTERM');
      await Promise.race([
        new Promise<void>((resolve) => serverProc?.once('exit', () => resolve())),
        new Promise<void>((resolve) => setTimeout(resolve, 3000)),
      ]);
      if (serverProc.exitCode === null) {
        serverProc.kill('SIGKILL');
      }
    }
    if (tmpDir) {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  test('工作台流程：建任務 → 等完成 → 逐段審閱改一段 → 送定稿 → 看到學習與重新匯出結果', async ({
    page,
  }) => {
    await page.goto(`${baseUrl}/studio/jobs/new`);

    await page.getByRole('tab', { name: '匯入 raw_asr.json' }).click();
    await page.getByLabel('選擇 raw_asr.json 檔案').setInputFiles(FIXTURE_PATH);
    await expect(page.getByText('sample_asr_fixture.json')).toBeVisible();

    await page.getByRole('button', { name: '建立並開始處理' }).click();

    await expect(page).toHaveURL(/\/studio\/jobs\/[0-9a-f-]+$/);
    await expect(page.getByText('已完成')).toBeVisible({ timeout: 20_000 });

    await page.getByRole('button', { name: '開始審閱' }).click();
    await expect(page).toHaveURL(/\/studio\/jobs\/[0-9a-f-]+\/review$/);

    const editor = page.getByLabel('定稿編輯內容');
    await expect(editor).toHaveValue('今天檢查搜艾西封裝與端點偵測規則');
    await editor.fill('今天檢查SoIC封裝與端點偵測規則');

    await page.getByRole('button', { name: /送出定稿/ }).click();

    const modal = page.getByRole('dialog', { name: '定稿已送出並完成學習' });
    await expect(modal).toBeVisible();
    await expect(modal.getByText('SoIC').first()).toBeVisible();
    await expect(modal.getByText(/逐字稿 \(_transcript\.md\)/)).toBeVisible();
    await expect(modal.getByText(/字幕 \(\.srt\)/)).toBeVisible();
  });

  test('一鍵流程（E2E 假轉錄模式）：上傳錄音 → 處理中 → 結果 → 改說話者名稱', async ({
    page,
  }) => {
    await page.goto(`${baseUrl}/`);

    await expect(page.getByRole('button', { name: /系統狀態：可以開始/ })).toBeVisible();

    await page.locator('input[type="file"]').setInputFiles(wavPath);
    const titleInput = page.getByLabel('會議名稱');
    await expect(titleInput).toHaveValue('e2e_silent');
    await titleInput.fill('E2E 資安週會');

    await page.getByRole('button', { name: '開始處理' }).click();

    await expect(page).toHaveURL(/\/m\/[0-9a-f-]+$/);
    // 等待進入結果頁（逐字稿與說話者命名顯示）
    await expect(page.getByRole('heading', { name: 'E2E 資安週會' })).toBeVisible({
      timeout: 20_000,
    });
    await expect(page.getByText('收到，我會更新防火牆告警白名單')).toBeVisible({
      timeout: 20_000,
    });
    // 第一條 E2E 學習到的「搜艾西 → SoIC」別名會自動套用於後續任務
    await expect(page.getByText('今天檢查 SoIC 封裝與端點偵測規則')).toBeVisible();

    const speakerSection = page.getByRole('region', { name: '說話者命名' });
    const speaker00Input = speakerSection.locator('label', { hasText: 'SPEAKER_00' }).locator('input');
    await speaker00Input.fill('王經理');
    await speakerSection.getByRole('button', { name: '套用' }).click();

    await expect(speakerSection.getByText('已更新說話者名稱')).toBeVisible();
    await expect(page.getByText('王經理').first()).toBeVisible();

    // 重新整理確認持久寫回逐字稿與字幕
    await page.reload();
    await expect(page.getByText('王經理').first()).toBeVisible();
    await page.getByRole('tab', { name: '字幕' }).click();
    await expect(page.getByText(/\[王經理\]/)).toBeVisible();
  });
});
