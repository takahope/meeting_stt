// 以 Rollup 實際採用的模組為準，另納入 CSS、字型及圖示的上游聲明。
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = fileURLToPath(new URL('../', import.meta.url));
const root = resolve(web, '..');
const read = path => readFileSync(path, 'utf8');
const approved = JSON.parse(read(join(root, 'licenses/frontend.json')));
const extras = ['tailwindcss', '@tailwindcss/forms', '@fontsource/inter', '@fontsource/jetbrains-mono', '@fontsource/noto-sans-tc'];

function collect(ids) {
  const packages = new Map();
  for (const id of ids) {
    const path = id.replace(/^\0/, '').replaceAll('\\', '/');
    if (!path.includes('/node_modules/')) continue;
    let dir = dirname(path);
    while (true) {
      const manifest = join(dir, 'package.json');
      if (existsSync(manifest)) {
        const { name, version, license } = JSON.parse(read(manifest));
        if (name && version) {
          if (!license || approved[name] !== license) throw Error('請審查新增或變更的授權 ' + name + ' ' + license);
          const files = readdirSync(dir, {withFileTypes: true})
            .filter(f => f.isFile() && /^(license|licence|copying|notice)([.-]|$)/i.test(f.name))
            .map(f => read(join(dir, f.name))).filter(s => s.trim());
          if (!files.length) throw Error('找不到授權原文 ' + name);
          packages.set(name + '@' + version, [license, ...files].join('\n'));
          break;
        }
      }
      if (dirname(dir) === dir || !dir.replaceAll('\\', '/').includes('/node_modules/')) throw Error('找不到套件 ' + id);
      dir = dirname(dir);
    }
  }
  return [...packages].sort().map(([name, body]) => name + ' · ' + body).join('\n\n');
}

function documents(modules) {
  const files = new Map();
  const index = [];
  function add(file, title, body) {
    if (!body.trim()) throw Error('缺少文件 ' + file);
    files.set('licenses/' + file, body);
    index.push({file, title});
  }
  add('project.txt', 'MeetingSTT 使用授權', read(join(root, 'COPYRIGHT')) + '\n' + read(join(root, 'LICENSE')));
  add('third-party.txt', '第三方聲明與原始碼取得方式', read(join(root, 'THIRD_PARTY_NOTICES.md')));
  add('models.txt', 'AI 模型與詞典', read(join(root, 'MODEL_LICENSES.md')));
  add('frontend.txt', '網頁套件與圖示', collect(modules) + '\n\nFeather\n' + read(join(root, 'licenses/frontend/Feather-MIT.txt')));
  add('fonts.txt', '字型與樣式', collect(extras.map(name => join(web, 'node_modules', name, 'package.json'))) +
    '\n\nNoto Sans TC\n' + read(join(root, 'licenses/fonts/NotoSansTC-OFL.txt')));
  files.set('licenses/index.json', JSON.stringify({version: null, files: index}));
  return files;
}

export function notices() {
  return {
    name: 'meeting-licenses',
    generateBundle(_, bundle) {
      const ids = new Set();
      for (const chunk of Object.values(bundle)) {
        if (chunk.type !== 'chunk') continue;
        for (const [id, module] of Object.entries(chunk.modules)) if (module.renderedLength) ids.add(id);
      }
      for (const [fileName, source] of documents(ids)) this.emitFile({type: 'asset', fileName, source});
    },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (!req.url?.startsWith('/licenses/')) return next();
        const modules = Object.keys(approved).filter(n => !extras.includes(n))
          .map(n => join(web, 'node_modules', n, 'package.json')).filter(existsSync);
        const text = documents(modules).get(req.url.slice(1));
        if (!text) return next();
        res.setHeader('Content-Type', req.url.endsWith('.json') ? 'application/json' : 'text/plain; charset=utf-8');
        res.end(text);
      });
    },
  };
}
