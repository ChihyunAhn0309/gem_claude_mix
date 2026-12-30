// Run with Node 20+ from any path. Uses only built-ins and synthetic data.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const cp=require('node:child_process');
const R=require('./relay.js');
const here=name=>path.join(__dirname,name);
const read=name=>fs.readFileSync(here(name),'utf8');
const cli=(...args)=>cp.spawnSync(process.execPath,[here('relay.js'),...args],{encoding:'utf8'});
const sample=R.sample();
assert.deepEqual(R.handoff('## 진행 기록\r\n확인\r\n\r\n## 다음 한 단계\r\n실험'),{progress:'확인',next:'실험'});
assert.equal(R.handoff('## 진행 기록\n진행 중'),null);
assert.equal(R.handoff('## 진행 기록\nA\n## 다음 한 단계\nB\n## 로컬 메모\nC'),null);
assert.deepEqual(R.parse(read('examples/practice.md')),sample);
assert.equal(R.markdown(R.blank()),read('templates/TASK.md').replace(/\r\n/g,'\n'));
for(const source of ['examples/paper.md','examples/practice.md','templates/TASK.md']){
  const t=R.parse(read(source));
  const md=R.markdown(t);
  assert.deepEqual(R.parse('\uFEFF'+md.replace(/\n/g,'\r\n')),t);
}
assert.throws(()=>R.parse(R.markdown(sample).replace('## 진행 기록','## 진행 상황')));
assert.throws(()=>R.parse(R.markdown(sample).replace('## 로컬 메모','## 다음 한 단계')));
assert.throws(()=>R.parse(R.markdown(sample).replace('relay-v1','relay-v2')));
assert.throws(()=>R.markdown({...sample,source:'## 로컬 메모\ntext'}));
assert.throws(()=>R.prompt(sample,'typo'));
assert.throws(()=>R.prompt(sample,'resume'));
assert.throws(()=>R.prompt(sample,'judge'));
assert.throws(()=>R.prompt(R.blank(),'review'));
assert.throws(()=>R.prompt({...sample,source:''},'review'));
const sampleB=R.dispute();
assert.equal(R.route(sample,'run'),'Claude');
assert.equal(R.route(sample,'review'),'Gemini');
assert.equal(R.route({...sample,kind:'paper'},'run'),'Gemini');
assert.equal(R.route({...sample,kind:'paper'},'review'),'Claude');
assert.equal(R.route(sampleB,'judge'),'ChatGPT');
assert.equal(R.route(sampleB,'resume'),'Codex');
assert.match(R.prompt(sampleB,'judge'),/주장 1/);
assert.doesNotMatch(R.prompt(sampleB,'review'),/주장 1/);
const tokens=Object.fromEntries(['title',...Object.keys(R.fields)].map(k=>[k,'<'+k+'>']));
const task={...sample,...tokens};
const whitelist={
  plan:['scope','accept','source'],run:['scope','accept','source'],
  review:['scope','accept','source','artifact'],checkpoint:[],
  resume:['scope','accept','source','artifact','progress','next'],
  judge:['scope','accept','source','artifact','progress','next']
};
for(const role of Object.keys(R.labels)) {
  const text=R.prompt(task,role);
  for(const [k,token] of Object.entries(tokens))
    assert.equal(text.includes(token),whitelist[role].includes(k),role+' '+k);
}
const out=cli('review',here('examples/practice.md'));
assert.equal(out.status,0,out.stderr);
assert.equal(out.stdout.trim(),R.prompt(sample,'review'));
assert.equal(cli('resume',here('examples/practice.md')).status,1);
assert.equal(cli('new',here('templates/TASK.md')).status,1);
console.log('PASS · Markdown, role routing, handoff fields, local notes, CLI and overwrite protection');
