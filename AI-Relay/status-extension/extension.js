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

async function readDigit(file, io = fs.promises) {
  try {
    const before = await io.lstat(file);
    if (!before.isFile() || before.size !== 1 || before.nlink !== 1) return null;
    const handle = await io.open(file, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0));
    try {
      const stat = await handle.stat();
      if (!stat.isFile() || stat.size !== 1 || stat.nlink !== 1 ||
          stat.dev !== before.dev || stat.ino !== before.ino) return null;
      const buf = Buffer.alloc(2);
      const { bytesRead } = await handle.read(buf, 0, 2, 0);
      if (bytesRead !== 1 || buf[0] < 48 || buf[0] > 53) return null;
      return { digit: buf[0] - 48, mtime: stat.mtimeMs };
    } finally {
      await handle.close();
    }
  } catch {
    return null; // Not created yet, removed, or inaccessible.
  }
}

function attach(vs, context, root = indicatorRoot(), read = readDigit, watch = fs.watch) {
  const bar = vs.window.createStatusBarItem(vs.StatusBarAlignment.Left, 5);
  bar.name = 'AI Relay 최근 단계';
  bar.command = command;
  const help = '\n현재 채팅의 실시간 설정이 아닙니다. 채팅만 바꾸고 요청을 보내지 않으면 갱신되지 않습니다.' +
    '\n클릭하면 전환 명령을 복사할 수 있습니다.';
  let targets = new Map(), revision = 0, watcher, retryOnFocus = false, timer, disposed = false;

  function display(item) {
    const value = !item ? '—' : (item.digit ? 'L' + item.digit : '꺼짐');
    bar.text = 'Relay 최근 ' + value;
    bar.tooltip = (item ? '최근 기록 · ' + item.name + ' · ' + new Date(item.mtime).toLocaleString('ko-KR')
      : '이 작업 폴더에서 확인할 수 있는 Relay 기록이 없습니다.') + help;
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
          if (name && (parent ? name !== path.basename(root) : !targets.has(name))) return;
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
exports._test = { filename, readDigit, attach };
