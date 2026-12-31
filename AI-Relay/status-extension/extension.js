'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const command = 'ai-relay-indicator.copy';
const choices = ['off', 'low', 'medium', 'high', 'xhigh', 'max'].map((effort, i) => ({
  label: i ? '/r' + i : '/roff',
  description: i ? 'L' + i + ' · ' + effort : 'Relay 끄기'
}));
choices.push(choices.shift());

function localPath(p, windows) {
  if (typeof p !== 'string' || p.includes('\0')) return false;
  return windows ? /^[a-z]:[\\/]/i.test(p) : /^\/(?!\/)/.test(p);
}

function filename(p, windows = process.platform === 'win32') {
  if (!localPath(p, windows)) return null;
  const impl = windows ? path.win32 : path.posix;
  // VS Code supplies absolute fsPaths. resolve also removes trailing non-root separators.
  const key = impl.resolve(p);
  return crypto.createHash('sha256').update(windows ? key.toLowerCase() : key, 'utf8')
    .digest('hex') + '.level';
}

function indicatorRoot() {
  const windows = process.platform === 'win32';
  const base = windows ? process.env.LOCALAPPDATA : path.join(os.homedir(), '.local', 'state');
  return localPath(base, windows) ? path.join(base, 'AI-Relay', 'indicators') : null;
}

async function readRecord(file, min, max, io) {
  try {
    const before = await io.lstat(file);
    if (!before.isFile() || before.size < min || before.size > max || before.nlink !== 1) return null;
    const handle = await io.open(file, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0));
    try {
      const stat = await handle.stat();
      if (!stat.isFile() || stat.size !== before.size || stat.nlink !== 1 ||
          stat.dev !== before.dev || stat.ino !== before.ino) return null;
      const buf = Buffer.alloc(stat.size + 1);
      const { bytesRead } = await handle.read(buf, 0, buf.length, 0);
      if (bytesRead !== stat.size || !Number.isFinite(stat.mtimeMs)) return null;
      // latin1 preserves the high bit so non-ASCII bytes cannot pass the allowlist.
      return { text: buf.toString('latin1', 0, bytesRead), mtime: stat.mtimeMs };
    } finally {
      await handle.close();
    }
  } catch {
    return null; // Not created yet, removed, or inaccessible.
  }
}

async function readDigit(file, io = fs.promises) {
  const row = await readRecord(file, 1, 1, io);
  return row && /^[0-5]$/.test(row.text) ? { digit: Number(row.text), mtime: row.mtime } : null;
}

const modelPattern = /^([1-5]) (neon|carbon|helium|hydrogen|unknown) (low|medium|high|xhigh|max|unknown) (match|low|high|unknown)$/;
const modelNames = { neon: 'Neon', carbon: 'Carbon', helium: 'Helium', hydrogen: 'Hydrogen', unknown: '' };
const strengths = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra', max: 'Max', unknown: '강도 미확인' };

async function readIndicator(file, io = fs.promises) {
  const level = await readDigit(file, io);
  if (!level?.digit) return level;
  // The hook commits .level last. An unpaired .model must never select a level or folder.
  const record = await readRecord(file.replace(/\.level$/, '.model'), 14, 26, io);
  if (!record || record.mtime > level.mtime || level.mtime - record.mtime > 2000) return level;
  const parsed = modelPattern.exec(record.text);
  if (!parsed || Number(parsed[1]) !== level.digit) return level;
  const [, , family, power, verdict] = parsed;
  if (power === 'unknown' && verdict !== 'unknown') return level;
  return { ...level, model: { family, power, verdict } };
}

function modelDisplay({ digit, model }) {
  const { family, power, verdict } = model;
  const selection = [modelNames[family], strengths[power]].filter(Boolean).join(' ');
  const warning = { low: '낮음', high: '높음' }[verdict];
  let text = selection;
  let detail = '\n요청 당시 Gemini · ' + selection;
  if (warning) {
    text += ' $(warning) ' + warning;
    detail += '\nL' + digit + ' 권장 강도보다 ' + (verdict === 'low' ? '낮습니다.' : '높습니다.') +
      ' 다음 요청 전에 앱의 모델 선택기를 확인하세요.';
  } else if (verdict === 'match') {
    detail += '\nL' + digit + ' 권장 강도와 일치합니다.';
  } else {
    if (power !== 'unknown') text += ' · 비교 미확인';
    detail += '\n권장 강도와 일치하는지 확인할 수 없습니다.';
  }
  if (family === 'neon' || family === 'carbon') {
    if (digit >= 4) detail += '\nL4·L5 권장 설정은 Neon Extra 또는 Carbon High(상한)입니다.';
    else if (warning) detail += '\nL' + digit + ' 권장 설정 · ' + modelNames[family] + ' ' + ['Low', 'Medium', 'High'][digit - 1];
  }
  return { text, detail };
}

function attach(vs, context, root = indicatorRoot(), read = readIndicator, watch = fs.watch) {
  const bar = vs.window.createStatusBarItem(vs.StatusBarAlignment.Left, 5);
  bar.name = 'AI Relay 최근 단계';
  bar.command = command;
  const help = '\n현재 채팅의 실시간 설정이 아닙니다. 채팅만 바꾸고 요청을 보내지 않으면 갱신되지 않습니다.' +
    '\n클릭하면 전환 명령을 복사할 수 있습니다.';
  let targets = new Map(), revision = 0, watcher, retryOnFocus = false, timer, disposed = false;

  function display(item) {
    const value = !item ? '—' : (item.digit ? 'L' + item.digit : '꺼짐');
    const info = item?.digit && item.model ? modelDisplay(item) : null;
    bar.text = 'Relay 최근 ' + value + (info ? ' · ' + info.text : '');
    bar.tooltip = (item ? '최근 기록 · ' + item.name + ' · ' + new Date(item.mtime).toLocaleString('ko-KR')
      : '이 작업 폴더에서 확인할 수 있는 Relay 기록이 없습니다.') + (info ? info.detail : '') + help;
    bar.show();
  }

  async function refresh() {
    if (disposed || !targets.size) return;
    const seq = ++revision;
    const rows = await Promise.all([...targets].map(async ([file, name]) => {
      const result = await read(path.join(root, file));
      return result && { ...result, name };
    }));
    if (disposed || seq !== revision) return;
    const latest = rows.reduce((a, b) => b && (!a || b.mtime > a.mtime) ? b : a, null);
    display(latest);
  }

  function stop() {
    ++revision;
    clearTimeout(timer);
    watcher?.close();
    watcher = undefined;
  }

  function listen() {
    if (disposed || !targets.size) return;
    stop();
    // If the hook has not created indicators yet, watch its immediate parent only.
    for (const dir of [root, path.dirname(root)]) {
      try {
        const parent = dir !== root;
        const current = watch(dir, { persistent: false }, (event, name) => {
          if (disposed || watcher !== current) return;
          if (name && (parent ? name !== path.basename(root) : !targets.has(name.replace(/\.model$/, '.level')))) return;
          clearTimeout(timer);
          timer = setTimeout(() => {
            if (parent || !name) listen();
            void refresh();
          }, 60);
        });
        current.on('error', () => {
          if (watcher !== current) return;
          stop();
          retryOnFocus = true;
          void refresh();
        });
        watcher = current;
        retryOnFocus = parent;
        return;
      } catch { /* No polling if the hook is not installed. */ }
    }
    retryOnFocus = true;
  }

  function configure() {
    stop();
    bar.hide();
    targets = new Map();
    if (disposed || !root || vs.env.remoteName || !vs.workspace.isTrusted) return;
    const folders = vs.workspace.workspaceFolders || [];
    const entries = folders.map(f => [f.uri.scheme === 'file' && !f.uri.authority && filename(f.uri.fsPath), f.name]);
    if (!entries.length || entries.some(([key]) => !key)) return;
    targets = new Map(entries);
    display(null);
    listen();
    void refresh();
  }

  function recheck() {
    if (retryOnFocus) listen();
    void refresh();
  }

  context.subscriptions.push(bar, vs.commands.registerCommand(command, async () => {
    recheck();
    const selected = await vs.window.showQuickPick(choices, {
      title: 'AI Relay · 단계 명령 복사',
      placeHolder: '명령을 선택해 복사한 뒤 원하는 채팅에 붙여 넣으세요. 자동 전송되지 않습니다.'
    });
    if (selected && choices.includes(selected)) {
      await vs.env.clipboard.writeText(selected.label);
      vs.window.setStatusBarMessage('AI Relay · ' + selected.label + ' 복사됨', 2000);
    }
  }), vs.workspace.onDidChangeWorkspaceFolders(configure),
  vs.workspace.onDidGrantWorkspaceTrust(configure),
  vs.window.onDidChangeWindowState(e => { if (e.focused) recheck(); }),
  { dispose() { disposed = true; stop(); } });
  configure();
}

exports.activate = context => attach(require('vscode'), context);
exports._test = { filename, readDigit, readIndicator, attach };
