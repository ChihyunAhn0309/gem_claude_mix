'use strict';

const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { EventEmitter } = require('node:events');
const path = require('node:path');
const { filename, readDigit, attach } = require('./extension')._test;
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const tick = () => new Promise(resolve => setImmediate(resolve));
const digest = s => createHash('sha256').update(s).digest('hex') + '.level';

function folders(...names) {
  return names.map(name => ({ name, uri: { scheme: 'file', authority: '',
    fsPath: path.resolve(__dirname, name) } }));
}

function fixture(initial, rows = new Map(), config = {}) {
  const callbacks = {}, clipboard = [], reads = [], watchers = [];
  const subscribe = key => fn => { callbacks[key] = fn; return { dispose() {} }; };
  const bar = { hide() { this.visible = false; }, show() { this.visible = true; }, dispose() {} };
  const vs = {
    StatusBarAlignment: { Left: 1 },
    env: { remoteName: config.remote, clipboard: { async writeText(s) { clipboard.push(s); } } },
    workspace: { workspaceFolders: initial, isTrusted: !config.distrust,
      onDidChangeWorkspaceFolders: subscribe('change'), onDidGrantWorkspaceTrust: subscribe('trust') },
    commands: { registerCommand(id, fn) { assert.equal(id, bar.command); return subscribe('copy')(fn); } },
    window: { createStatusBarItem: () => bar, onDidChangeWindowState: subscribe('focus'),
      showQuickPick: async items => items[config.selection], setStatusBarMessage() {} }
  };
  const context = { subscriptions: [] };
  const root = path.resolve(__dirname, 'mock-indicators');
  const watch = (dir, opts, listener) => {
    if (config.missing) throw Error('ENOENT');
    const w = new EventEmitter();
    w.notify = listener;
    w.close = () => { w.closed = true; };
    watchers.push(w);
    return w;
  };
  const read = async file => {
    reads.push(file);
    assert.equal(path.dirname(file), root);
    return rows.get(path.basename(file)) || null;
  };
  attach(vs, context, root, read, watch);
  return { vs, callbacks, clipboard, reads, watchers, bar,
    close: () => context.subscriptions.forEach(d => d.dispose()) };
}

(async () => {
  assert.equal(filename('C:/ABC/../한글/FOO/', true), digest('c:\\한글\\foo'));
  assert.equal(filename('C:\\', true), digest('c:\\'));
  assert.equal(filename('/tmp/Sub/../MAIN/', false), digest('/tmp/MAIN'));
  assert.equal(filename('\\\\server\\share', true), null);
  assert.equal(filename('not-absolute', false), null);

  const stat = { isFile: () => true, size: 1, nlink: 1, mtimeMs: 777, dev: 1, ino: 2 };
  const fakeIO = value => ({ lstat: async () => stat, open: async () => ({
    stat: async () => stat, close: async () => {}, read: async buf => ({ bytesRead: buf.write(value) })
  }) });
  assert.deepEqual(await readDigit('sample', fakeIO('0')), { digit: 0, mtime: 777 });
  for (const v of ['6', 'a', '', '1\n']) assert.equal(await readDigit('sample', fakeIO(v)), null);

  const both = folders('A', 'B');
  const [a,b] = both.map(f => filename(f.uri.fsPath));
  const rows = new Map([[a, { digit: 3, mtime: 100 }], [b, { digit: 5, mtime: 90 }]]);
  const config = {};
  const ui = fixture(both, rows, config);
  await tick();
  assert.equal(ui.bar.text, 'Relay 최근 L3');
  assert.match(ui.bar.tooltip, /채팅만/);
  assert.equal(ui.reads.length, 2);
  ui.watchers[0].notify('change', 'unrelated.level');
  await wait(90);
  assert.equal(ui.reads.length, 2);
  rows.set(b, { digit: 0, mtime: 101 });
  ui.watchers[0].notify('rename', b);
  await wait(90);
  assert.equal(ui.bar.text, 'Relay 최근 꺼짐');
  await ui.callbacks.copy();
  assert.deepEqual(ui.clipboard, []);
  for (let i = 0; i < 6; ++i) {
    config.selection = i;
    await ui.callbacks.copy();
  }
  assert.deepEqual(ui.clipboard, ['/r1','/r2','/r3','/r4','/r5','/roff']);
  ui.vs.workspace.workspaceFolders = folders('C');
  ui.callbacks.change();
  assert.equal(ui.bar.text, 'Relay 최근 —');
  await tick();
  assert.equal(ui.bar.text, 'Relay 최근 —');
  ui.close();
  assert.ok(ui.watchers.every(w => w.closed));

  for (const blocked of [fixture([], rows), fixture(both, rows, { remote: 'ssh-remote' }),
    fixture(both, rows, { distrust: true }), fixture([...both, { uri: { scheme: 'vscode-remote' } }], rows)]) {
    assert.equal(blocked.bar.visible, false);
    assert.equal(blocked.reads.length + blocked.watchers.length, 0);
    blocked.close();
  }
  const conf = { missing: true };
  const empty = new Map();
  const ui2 = fixture([both[0]], empty, conf);
  await tick();
  assert.equal(ui2.bar.text, 'Relay 최근 —');
  conf.missing = false;
  empty.set(a, { digit: 4, mtime: 99 });
  ui2.callbacks.focus({ focused: true });
  await tick();
  assert.equal(ui2.bar.text, 'Relay 최근 L4');
  ui2.close();

  let release;
  const pending = new Map([[a, new Promise(r => { release = r; })]]);
  const race = fixture([both[0]], pending);
  race.vs.workspace.workspaceFolders = [both[1]];
  race.callbacks.change();
  release({ digit: 1, mtime: 500 });
  await tick();
  assert.equal(race.bar.text, 'Relay 최근 —');
  race.close();
  console.log('PASS: hashing, strict byte parsing, newest root, changes, copy only, scope, missing folder, races');
})().catch(e => { console.error(e); process.exitCode = 1; });
