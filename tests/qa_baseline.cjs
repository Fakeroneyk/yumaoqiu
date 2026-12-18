'use strict';
// REVIEW-006. Offline independent design review. Uses synthetic video only.
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { createHash } = require('node:crypto');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const root = path.resolve(__dirname, '..');
const qa = path.join(root, '.local', 'qa');
fs.mkdirSync(qa, { recursive: true });
const dir = fs.mkdtempSync(path.join(qa, 'run-'));
const demo = path.join(root, '羽迹-v1.0-交互Demo.html');
const synthetic = path.join(dir, 'synthetic.mp4');
const report = {
  software: { node: process.version, playwright: require('playwright/package.json').version },
  hashes: {}, checks: [], dialogs: [], pageErrors: [], networkAttempts: 0,
};
function record(id, ok, data) {
  report.checks.push({ id, ok, data });
  console.log(ok ? 'PASS' : 'FAIL', id, JSON.stringify(data));
}
function inspect() {
  const hashes = {};
  for (const file of ['产品设计','技术设计','交互Demo']) {
    hashes[file] = createHash('sha256').update(fs.readFileSync(path.join(root, '羽迹-v1.0-' + file + '.html'))).digest('hex');
  }
  return hashes;
}
async function main() {
  report.hashes = inspect();
  execFileSync('ffmpeg', ['-hide_banner','-v','error','-nostdin','-n','-f','lavfi','-i',
    'testsrc2=size=320x180:rate=20:duration=8','-an','-c:v','libx264','-pix_fmt','yuv420p','-g','10',synthetic]);
  const browser = await chromium.launch({channel:'chrome',headless:true,
    args:['--disable-background-networking','--disable-component-update','--no-first-run','--disable-sync']});
  try {
    report.software.chrome = browser.version();
    const ctx = await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:true,
      viewport:{width:1440,height:1024}});
    await ctx.route(/^https?:/i, route => {report.networkAttempts++; return route.abort()});
    const page = await ctx.newPage();
    page.setDefaultTimeout(6000);
    page.on('pageerror', err => report.pageErrors.push(err.message));
    page.on('dialog', dialog => {report.dialogs.push(dialog.message()); return dialog.accept()});
    const loc = selector => page.locator(selector);
    const read = async selector => (await loc(selector).innerText()).replace(/\s+/g,' ').trim();
    const open = id => loc('#vNav a[href="#' + id + '"]').click();
    const action = id => loc('[data-rv="' + id + '"]').click();
    const mark = async (time, outcome) => {
      await loc('#wsVideo').evaluate((v,t) => { v.pause(); v.currentTime=t; }, time);
      await page.waitForFunction(t => {
        const v = document.querySelector('#wsVideo');
        return !v.seeking && Math.abs(v.currentTime - t)<0.001;
      }, time);
      await loc('#wsOutcome').selectOption({label:outcome});
      await loc('#wsAdd').click();
    };
    const download = async filename => {
      const waiting = page.waitForEvent('download');
      await loc('#wsExport').click();
      const output = path.join(dir, filename);
      await (await waiting).saveAs(output);
      return JSON.parse(fs.readFileSync(output, 'utf8'));
    };
    await page.goto(pathToFileURL(demo).href);
    const n = await loc('#wsSkill option').count();
    record('TEST-QA-01', n === 74, {skillOptionsExcludingUnknown:n-1});
    await loc('#videoInput').setInputFiles(synthetic);
    await page.waitForFunction(() => /快速抽样完成|分析未完成/.test(document.querySelector('#wsStatus').innerText), null, {timeout:60000});
    record('TEST-QA-02', /快速抽样完成/.test(await read('#wsStatus')), {
      result:await read('#wsStatus'),backend:await read('#wsBackend'),frames:await read('#wsCounts')
    });
    const scene = loc('#wsSections select').first();
    await scene.selectOption('1');
    await mark(5, '得分');
    const start = await read('#wsSummary');
    await scene.selectOption('3');
    const after = await read('#wsSummary');
    record('TEST-QA-03', /1 得/.test(start) && !/1 得/.test(after),
      {before:start,scene:await read('#wsExplain'),after});
    await scene.selectOption('1');
    await mark(5.70, '失分');
    const before = await download('before.json');
    const restore = async name => {
      const old = await read('#wsReadMsg');
      const dialogsBefore = report.dialogs.length;
      await loc('#wsRead').setInputFiles(path.join(dir, name));
      // A second successful import may have identical feedback.
      await page.waitForFunction(x => {
        const m = document.querySelector('#wsReadMsg').innerText;
        return m && m !== x;
      }, old, {timeout:1500}).catch(err => {
        if (report.dialogs.length===dialogsBefore) throw err;
      });
      return read('#wsReadMsg');
    };
    const okRestore = await restore('before.json');
    record('TEST-QA-04', /^已恢复 2 条/.test(okRestore), {marks:before.marks.map(x=>x.t),message:okRestore});
    await mark(5.35,'得分');
    const conflicting = await download('conflicting.json');
    const conflictRestore = await restore('conflicting.json');
    record('TEST-QA-05', /^已恢复 2 条/.test(conflictRestore) && conflicting.marks.map(x=>x.t).join(',')==='5,5.7',
      {marks:conflicting.marks.map(x=>x.t),message:conflictRestore});
    const count = report.dialogs.length;
    await loc('#wsMarks').getByRole('button',{name:'删除',exact:true}).first().click();
    const undoVisible = await page.getByRole('button',{name:/撤销/}).filter({visible:true}).count()>0;
    record('TEST-QA-06', undoVisible || report.dialogs.length>count, {
      confirmation:report.dialogs.length>count,undoVisible,remaining:(await download('deleted.json')).marks.length
    });
    await loc('#videoInput').setInputFiles({name:'broken.mp4',mimeType:'video/mp4',buffer:Buffer.from('invalid')});
    await page.waitForFunction(()=>document.querySelector('#wsError').innerText.includes('不能读取'));
    const disabled = await loc('#wsAdd').isDisabled();
    if(!disabled) {
      await loc('#wsOutcome').selectOption({label:'得分'});
      await loc('#wsAdd').click();
    }
    record('TEST-QA-07', !/1 得/.test(await read('#wsSummary')), {
      error:await read('#wsError'),disabled,summary:await read('#wsSummary')
    });
    await open('models');
    await action('svc2');
    await action('saveModel');
    await action('test');
    const blocked = await read('#rvTestResult');
    record('TEST-QA-08', /拦截.*本机规则/.test(blocked), blocked);
    await action('privacy');
    await action('disablePrivacy');
    await action('test');
    const preview = await read('#rvDialog');
    await action('dismiss');
    const cancelled = await read('#rvTestResult');
    await action('test');
    await action('sendmodels');
    const result = await read('#rvTestResult');
    await action('test');
    const repeats = await loc('#rvDialog').isVisible();
    await action('dismiss');
    record('TEST-QA-09',/E1.*E2.*计费/.test(preview) && !cancelled && /已模拟授权/.test(result) && repeats,
      {cancelled,result,repeats});
    await action('privacy');
    await action('svc3');
    await loc('#rvURL').fill('http://127.0.0.1:43123/v1');
    await loc('#rvModel').fill('qa-example');
    await action('saveModel');
    await action('test');
    const local = await read('#rvTestResult');
    record('TEST-QA-10', /本机规则/.test(local), {privacy:await loc('[data-rv=privacy]').getAttribute('aria-checked'),local});
    await open('growth');
    const addRow = async (date,ok,total,skip) => {
      for (const [field,value] of Object.entries({Date:date,Context:'QA',OK:ok,Total:total,Skip:skip})) {
        await loc('#gp4'+field).fill(String(value));
      }
      await loc('#gp4Submit').click();
      const error = await read('#gp4FormError');
      if (error) throw new Error(error);
    };
    await addRow('2025-04-01',2,4,0);
    await addRow('2025-04-01',3,6,0);
    await addRow('2025-04-02',0,0,9);
    await addRow('2025-04-03',8,10,0);
    const stats = await read('#gp4Stats');
    const advice = await read('#gp4Advice');
    record('TEST-QA-11', /5 \/ 10/.test(stats) && /8 \/ 10/.test(stats) && /机会偏少/.test(advice), {stats,advice});
    record('TEST-QA-12', !/比首次[高低]|较首次\s*[+-]/.test(stats+advice) && !await loc('#gp4Stats .gp4Rise').count(),
      {stats,advice});
    await addRow('2025-04-04',9,9,0);
    const low = await read('#gp4Advice');
    await addRow('2025-04-04',0,1,0);
    const high = await read('#gp4Advice');
    record('TEST-QA-13', /机会偏少/.test(low) && !/机会偏少/.test(high) && /40 个百分点/.test(high), {low,high});
    await loc('#gp4Kinds [data-kind=play]').click();
    record('TEST-QA-14', await loc('#gp4Stats').isHidden() && /训练成绩不能代替比赛结果/.test(await read('#gp4Advice')),await read('#gp4Advice'));
    await open('localhub');
    await action('pause');
    await action('power');
    await action('power');
    record('TEST-QA-15', /手动暂停/.test(await read('#localhub .rvHero')) && await loc('[data-rv=next]').isDisabled(),
      await read('#localhub .rvHero'));
    await open('workspace');
    const different = path.join(dir,'different.mp4');
    execFileSync('ffmpeg', ['-hide_banner','-v','error','-nostdin','-n','-f','lavfi','-i',
      'color=c=black:size=320x180:rate=20:duration=8','-an','-c:v','libx264','-pix_fmt','yuv420p','-g','10',different]);
    const black = fs.readFileSync(different);
    const size = fs.statSync(synthetic).size;
    const padding = Buffer.alloc(size - black.length);
    padding.writeUInt32BE(padding.length);
    padding.write('free',4);
    const swapped = Buffer.concat([black,padding]);
    await loc('#videoInput').setInputFiles({name:'synthetic.mp4',mimeType:'video/mp4',buffer:swapped});
    await page.waitForFunction(() => /快速抽样完成/.test(document.querySelector('#wsStatus').innerText), null,{timeout:60000});
    const prior = report.dialogs.length;
    const data = await restore('before.json');
    record('TEST-QA-18', !/^已恢复/.test(data), {
      distinct:!swapped.equals(fs.readFileSync(synthetic)),sameSize:swapped.length===before.size,
      equalDuration:await loc('#wsVideo').evaluate((v,d)=>v.duration===d,before.duration),
      confirmation:prior<report.dialogs.length,data
    });
    // Consume actual exported demo fixtures, independently reconstruct scores.
    const csv = [];
    let unique=true, cumulative=true, mistakes=true, sorted=true;
    const rankingCounterexamples = [];
    for (const mode of [0,1]) {
      await open('capture');
      await loc('#mxModes button').nth(mode).click();
      await open('match');
      for (const player of mode ? [0,1,2,3] : [0,2]) {
        await loc('#mxPick').selectOption(String(player));
        const promise=page.waitForEvent('download');
        await loc('#mxCSV').click();
        const target=path.join(dir,'sample-'+mode+'-'+player+'.csv');
        await (await promise).saveAs(target);
        const rows=fs.readFileSync(target,'utf8').trim().split(/\r?\n/).slice(1).map(s=>s.slice(1,-1).split('","'));
        const last=[[0,0],[0,0]];
        for (const row of rows) {
          const score=last[Number(row[2])-1];
          score[row[7]==='得分'?0:1]++;
          cumulative &&= Number(row[5])===score[0] && Number(row[6])===score[1];
        }
        unique &&= rows.length===(mode===0?78:77) && new Set(rows.map(r=>r[2]+'-'+r[3])).size===rows.length;
        const own=rows.filter(r=>r[7]==='失分' && r[12]===r[1]).length;
        const displayed=Number(await read('#mxScoreboard .mxKpis > div:last-child strong'));
        mistakes &&= own===displayed;
        csv.push({mode,player,last,own,displayed});
        await loc('#mxRank button').nth(1).click();
        const sizes=await loc('#mxWeak button').evaluateAll(buttons=>buttons.map(b=>Number(b.children[1].textContent.split('/').at(-1))));
        if (sizes.some((size,i)=>size<6 && sizes.slice(i+1).some(n=>n>=6))) {
          sorted=false;
          rankingCounterexamples.push({mode,player,sizes});
        }
      }
    }
    record('TEST-QA-19',unique && cumulative && mistakes,csv);
    record('TEST-QA-20',sorted,rankingCounterexamples);
    await ctx.close();
    record('TEST-QA-16', report.networkAttempts===0 && !report.pageErrors.length,
      {httpAttempts:report.networkAttempts,pageErrors:report.pageErrors});
  } finally {
    await browser.close();
  }
  record('TEST-QA-17', JSON.stringify(inspect())===JSON.stringify(report.hashes), report.hashes);
}
main().catch(error => {
  report.interrupted = error.message;
  console.error(error);
  process.exitCode=2;
}).finally(() => {
  fs.writeFileSync(path.join(dir,'report.json'), JSON.stringify(report,null,2));
  console.log(path.relative(root,dir),report.checks.filter(c=>c.ok).length+'/'+report.checks.length);
  if(!process.exitCode && report.checks.some(c=>!c.ok)) process.exitCode=1;
});
