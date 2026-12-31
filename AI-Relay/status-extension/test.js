'use strict';

const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { EventEmitter } = require('node:events');
const path = require('node:path');
const { filename, readDigit, readIndicator, attach } = require('./extension')._test;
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

  const opened = [];
  function pair(digit, model, before = {}, after = {}) {
    const data = Buffer.from(model ?? '', 'latin1');
    const meta = { ...stat, ino: 3, size: data.length, mtimeMs: 3000, ...before };
    const level = { ...stat, mtimeMs: 5000 };
    return readIndicator('sample.level', {
      lstat: async file => {
        if (file === 'sample.level') return level;
        if (file === 'sample.model' && model !== undefined) return meta;
        throw Error('ENOENT');
      },
      open: async file => {
        opened.push(file);
        const isModel = file === 'sample.model';
        return {
          stat: async () => isModel ? { ...meta, ...after } : level,
          read: async buf => ({ bytesRead: isModel ? data.copy(buf) : buf.write(digit) }),
          close: async () => {}
        };
      }
    });
  }
  const good = '3 neon high match';
  const legacy = { digit: 3, mtime: 5000 };
  assert.deepEqual(await pair('0', good), { digit: 0, mtime: 5000 });
  assert.deepEqual(await pair('6', good), null);
  assert.deepEqual(opened, ['sample.level', 'sample.level']);
  assert.deepEqual(await pair('3'), legacy);
  for (const before of [{ nlink: 2 }, { isFile: () => false }, { size: 27 }]) {
    assert.deepEqual(await pair('3', good, before), legacy);
  }
  assert.ok(!opened.includes('sample.model'));
  assert.deepEqual(await pair('3', good, { size: good.length - 1 }), legacy);
  assert.deepEqual(await pair('3', good, { size: good.length + 1 }), legacy);
  for (const after of [{ dev: 2 }, { ino: 4 }, { nlink: 2 }, { size: 18 }, { isFile: () => false },
    { mtimeMs: 2999 }, { mtimeMs: 5001 }, { mtimeMs: NaN }]) {
    assert.deepEqual(await pair('3', good, {}, after), legacy);
  }
  for (const v of ['0 neon high match', '2 neon high match', '3 Neon high match', '3 test high match',
    '3 neon HIGH match', '3 neon high ok', '3 neon  high match', '3 neon unknown match',
    '3 \xEEeon high match', good + '\n', good + '\0', good + ' extra']) {
    assert.deepEqual(await pair('3', v), legacy);
  }
  assert.deepEqual(await pair('3', good), { ...legacy, model: { family: 'neon', power: 'high', verdict: 'match' } });
  assert.equal((await pair('5', '5 hydrogen unknown unknown')).model.family, 'hydrogen');
  assert.equal((await pair('3', '3 neon low low')).model.verdict, 'low');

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
  ui.watchers[0].notify('change', 'unrelated.model');
  await wait(90);
  assert.equal(ui.reads.length, 2);
  rows.set(a, await pair('3', good));
  ui.watchers[0].notify('rename', a.replace(/\.level$/, '.model'));
  await wait(90);
  assert.equal(ui.bar.text, 'Relay 최근 L3 · Neon High');
  assert.match(ui.bar.tooltip, /L3 권장 강도와 일치/);
  for (const [value, text, tip] of [
    ['3 neon low low', 'L3 · Neon Low $(warning) 낮음', /낮습니다.*모델 선택기/],
    ['1 carbon medium high', 'L1 · Carbon Medium $(warning) 높음', /높습니다.*모델 선택기/],
    ['4 neon xhigh match', 'L4 · Neon Extra', /Neon Extra/],
    ['5 carbon high match', 'L5 · Carbon High', /Carbon High\(상한\)/],
    ['2 unknown unknown unknown', 'L2 · 강도 미확인', /확인할 수 없습니다/],
    ['2 helium max unknown', 'L2 · Helium Max · 비교 미확인', /확인할 수 없습니다/],
    ['3 neon high match\n', 'L3', /최근 기록/]
  ]) {
    rows.set(a, await pair(value[0], value, { mtimeMs: 5000 }));
    ui.callbacks.focus({ focused: true });
    await tick();
    assert.equal(ui.bar.text, 'Relay 최근 ' + text);
    assert.match(ui.bar.tooltip, tip);
  }
  rows.set(a, await pair('3', good));
  rows.set(b, { digit: 0, mtime: 5001 });
  ui.watchers[0].notify('rename', b);
  await wait(90);
  assert.equal(ui.bar.text, 'Relay 최근 꺼짐');
  assert.doesNotMatch(ui.bar.tooltip, /Neon|권장/);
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
  console.log('PASS: hashing, strict bytes, file safety, model pairing, warnings, newest root, changes, copy only, scope, missing folder, races');
})().catch(e => { console.error(e); process.exitCode = 1; });
