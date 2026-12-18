'use strict';
// REVIEW-008. Offline independent design review. Uses synthetic video only.
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { createHash } = require('node:crypto');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const root = path.resolve(__dirname, '..');
const qa = path.join(root, '.local', 'qa');
fs.mkdirSync(qa, { recursive: true });
const dir = fs.mkdtempSync(path.join(qa, 'draft-'));
const draft = path.join(root,'out','v1.1');
const demo = path.join(draft, '羽迹-v1.1-交互Demo.html');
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
    hashes['v1.1-'+file] = createHash('sha256').update(fs.readFileSync(path.join(draft, '羽迹-v1.1-' + file + '.html'))).digest('hex');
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
    let dismissOnce=false;
    page.on('dialog', dialog => {
      report.dialogs.push(dialog.message());
      if (dismissOnce) {dismissOnce=false;return dialog.dismiss()}
      return dialog.accept();
    });
    const loc = selector => page.locator(selector);
    const read = async selector => (await loc(selector).innerText()).replace(/\s+/g,' ').trim();
    const open = id => loc('#vNav a[href="#' + id + '"]').click();
    const action = id => loc('[data-rv="' + id + '"]').click();
    const mark = async (time, outcome, useKey=false) => {
      await loc('#wsVideo').evaluate((v,t) => { v.pause(); v.currentTime=t; }, time);
      await page.waitForFunction(t => {
        const v = document.querySelector('#wsVideo');
        return !v.seeking && Math.abs(v.currentTime - t)<0.001;
      }, time);
      await loc('#wsOutcome').selectOption({label:outcome});
      await loc('#wsAdd').focus();
      if (useKey) await page.keyboard.press('m');
      else await loc('#wsAdd').click();
    };
    // Pace export bursts so Chrome's per-page download limiter does not
    // swallow a browser event after ten consecutive downloads.
    const pace=()=>new Promise(next=>setTimeout(next,180));
    const download = async (filename,selector='#wsExport') => {
      await pace();
      const waiting = page.waitForEvent('download');
      await loc(selector).click();
      const output = path.join(dir, filename);
      await (await waiting).saveAs(output);
      return JSON.parse(fs.readFileSync(output, 'utf8'));
    };
    await page.goto(pathToFileURL(demo).href);
    const n = await loc('#wsSkill option').count();
    record('TEST-QA-01', n === 74, {skillOptionsExcludingUnknown:n-1});
    const broken = {name:'broken.mp4',mimeType:'video/mp4',buffer:Buffer.from('invalid')};
    await loc('#videoInput').setInputFiles(broken);
    await page.waitForFunction(()=>document.querySelector('#wsError').innerText.includes('不能读取'));
    const disabled = await loc('#wsAdd').isDisabled();
    const emptyBefore = await loc('#wsLoaded').isHidden();
    await loc('#videoInput').setInputFiles(synthetic);
    await page.waitForFunction(() => /快速抽样完成|分析未完成/.test(document.querySelector('#wsStatus').innerText), null, {timeout:60000});
    record('TEST-QA-02', /快速抽样完成/.test(await read('#wsStatus')), {
      result:await read('#wsStatus'),backend:await read('#wsBackend'),frames:await read('#wsCounts')
    });
    const scene = loc('#wsSections select').first();
    // Deletion of the last entry leaves only the undo history. No manual
    // scene override or other work should be required to trigger protection.
    const undo=()=>loc('#wsUndoMark').click();
    await mark(3,'得分');
    const onlyMark=(await download('only.json')).marks;
    await loc('#wsMarks').getByRole('button',{name:'删除',exact:true}).click();
    const emptyMarks=!await loc('#wsMarks details').count();
    const unload=await page.evaluate(()=>!window.dispatchEvent(new Event('beforeunload',{cancelable:true})));
    const lastDialogs=report.dialogs.length;
    for(const key of ['Close','Scan','Whole']){
      dismissOnce=true;await loc('#ws'+key).click();
    }
    dismissOnce=true;await loc('#videoInput').setInputFiles(synthetic);
    await page.waitForFunction(()=>document.querySelector('#wsError').textContent.includes('已取消换片'));
    const protections=report.dialogs.slice(lastDialogs);
    await undo();
    const back=(await download('onlyBack.json')).marks;
    record('TEST-QA-47',emptyMarks&&unload&&protections.length===4&&protections.every(msg=>/撤销历史/.test(msg))&&
      back.length===1&&JSON.stringify(back)===JSON.stringify(onlyMark),{emptyMarks,unload,protections,recovered:back.length});
    await undo();
    const fineScan=async time=>{
      await loc('#wsVideo').evaluate((v,t)=>{v.pause();v.currentTime=t},time);
      await page.waitForFunction(t=>{const v=document.getElementById('wsVideo');return !v.seeking&&Math.abs(v.currentTime-t)<0.001},time);
      await loc('#wsMore').click();
      await page.waitForFunction(()=>document.getElementById('wsStop').hidden&&document.querySelector('#wsStatus').textContent.includes('精扫完成'),null,{timeout:60000});
    };
    await fineScan(0);
    await scene.selectOption('1');
    await mark(4,'得分');
    const firstFine=await download('firstFine.json');
    const onePoint=await read('#wsSummary');
    await fineScan(0);
    const repeatedFine=await download('repeatFine.json');
    const excluded=await read('#wsSummary');
    await undo();
    const reverted=await download('undoFine.json');
    record('TEST-QA-48',firstFine.segments.length===2&&firstFine.segments[0].fine&&repeatedFine.segments.length===2&&
      repeatedFine.segments[0].override===1&&repeatedFine.marks[0].review&&!/1 得/.test(excluded)&&/1 得/.test(onePoint)&&
      await read('#wsSummary')===onePoint&&JSON.stringify(reverted)===JSON.stringify(firstFine),
      {fineRanges:repeatedFine.segments.map(s=>[s.start,s.end,s.override]),pending:repeatedFine.marks[0].review,excluded,scoreBack:await read('#wsSummary')});
    const setClass=(i,c)=>loc('#wsSections select').nth(i).selectOption(c);
    await setClass(1,'3');
    const conflict=await read('#wsVerdict'),tally=await read('#wsCounts');
    const activeRow=async()=>Number(await loc('#wsSections .wsActive select').getAttribute('data-set'));
    const cycle=[];
    for(let i=0;i<2;i++){await loc('#wsQueue').click();cycle.push(await activeRow())}
    await mark(5,'失分');
    const conflictOmitted=!/1 失/.test(await read('#wsSummary'));
    await undo();await undo();
    const resolved=await read('#wsVerdict');
    record('TEST-QA-49',/重叠冲突/.test(conflict)&&/2 段待确认/.test(tally)&&cycle.join(',')==='0,1'&&
      conflictOmitted&&!await loc('#wsQueue').count()&&!/冲突/.test(resolved)&&await read('#wsSummary')===onePoint,
      {conflict,tally,cycle,conflictOmitted,resolved});
    await undo();await undo();await undo();
    record('TEST-QA-50',await loc('#wsSections select').count()===1&&await scene.inputValue()===''&&
      !await loc('#wsUndoMark').isEnabled()&&!await loc('#wsMarks details').count()&&/9 帧/.test(await read('#wsCounts')),
      {counts:await read('#wsCounts'),undoEnabled:await loc('#wsUndoMark').isEnabled()});
    await scene.selectOption('1');
    const teaching=[];
    for(const name of ['拨腰','阅读比赛能力','球路组织能力','停顿/假动作','贴拍发力','鱼跃救球']){
      await loc('#wsSkill').selectOption({label:name});
      await mark(3,'得分');
      teaching.push({name,omitted:/仅教学，不汇总/.test(await read('#wsMarks'))&&!/1 得/.test(await read('#wsSummary'))});
      await loc('#wsUndoMark').click();
    }
    await loc('#wsSkill').selectOption({index:0});
    record('TEST-QA-39',teaching.every(t=>t.omitted),teaching);
    await mark(5, '得分');
    const start = await read('#wsSummary');
    await scene.selectOption('3');
    const after = await read('#wsSummary');
    record('TEST-QA-03', /1 得/.test(start) && !/1 得/.test(after),
      {before:start,scene:await read('#wsExplain'),after});
    await loc('#wsUndoMark').click();
    record('TEST-QA-21',await read('#wsSummary')===start && await scene.inputValue()==='1',await read('#wsSummary'));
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
    const rejected = await read('#wsReadMsg');
    const conflicting = await download('conflicting.json');
    const conflictRestore = await restore('conflicting.json');
    record('TEST-QA-05', /多条/.test(rejected) && /^已恢复 2 条/.test(conflictRestore) && conflicting.marks.map(x=>x.t).join(',')==='5,5.7',
      {marks:conflicting.marks.map(x=>x.t),message:conflictRestore});
    const count = report.dialogs.length;
    await loc('#wsMarks').getByRole('button',{name:'删除',exact:true}).first().click();
    const undoVisible = await loc('#wsUndoMark').isEnabled();
    const deleted = await download('deleted.json');
    await loc('#wsUndoMark').click();
    const undone = await download('undone.json');
    record('TEST-QA-06', undoVisible && deleted.marks.length===1 &&
      JSON.stringify(undone.marks)===JSON.stringify(conflicting.marks), {
        confirmation:report.dialogs.length>count,undoVisible,remaining:deleted.marks.length,undoCount:undone.marks.length
    });
    await loc('#videoInput').setInputFiles(broken);
    await page.waitForFunction(()=>document.querySelector('#wsError').innerText.includes('不能读取'));
    const same=await download('rejected.json');
    record('TEST-QA-07',disabled && emptyBefore && same.file===before.file &&
      JSON.stringify(undone.marks)===JSON.stringify(same.marks),{
        initialDisabled:disabled,emptyBefore,error:await read('#wsError'),kept:same.file,keptCount:same.marks.length
    });
    for (const gap of [449,450,451]) {
      await mark(2,'得分');
      const base = await download('base'+gap+'.json');
      const prior = report.dialogs.length;
      await mark((2000+gap)/1000,'失分');
      const replaced = report.dialogs.length>prior;
      const shifted = await download('gap'+gap+'.json');
      const times=shifted.marks.slice(0,-2).map(m=>Math.round(m.t*1000));
      const restoreText=await restore('gap'+gap+'.json');
      const decoded=await download('decoded'+gap+'.json');
      await loc('#wsUndoMark').click(); // undo restore
      await loc('#wsUndoMark').click(); // undo add/replace
      const old = await download('undo'+gap+'.json');
      record('TEST-QA-'+(gap-427),replaced===(gap===449) && times.join(',')===(gap===449?'2449':'2000,'+(2000+gap)) &&
        /^已恢复/.test(restoreText) && JSON.stringify(shifted.marks.map(m=>m.t))===JSON.stringify(decoded.marks.map(m=>m.t)) &&
        JSON.stringify(old.marks)===JSON.stringify(base.marks), {gap,times,replaced,restoreText});
      await loc('#wsUndoMark').click(); // undo initial add
    }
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
    await action('test');
    await loc('#rvHoldConsent').check();
    await action('sendmodels');
    await action('expire');
    const expired = await read('#rvTestResult');
    await action('test');
    await loc('#rvHoldConsent').check();
    await action('sendmodels');
    await action('dispatchNow');
    await action('privacy');
    const revoked=await read('#rvTestResult');
    record('TEST-QA-25', /过期|失效/.test(expired) && /迟到响应丢弃/.test(revoked) && !await loc('[data-rv=receive]').count(),{expired,revoked});
    await action('svc3');
    await loc('#rvURL').fill('http://127.0.0.1:43123/v1');
    await loc('#rvModel').fill('qa-example');
    await action('saveModel');
    await action('test');
    const local = await read('#rvTestResult');
    record('TEST-QA-10', /本机规则/.test(local), {privacy:await loc('[data-rv=privacy]').getAttribute('aria-checked'),local});
    await open('growth');
    const addRow = async (date,ok,total,skip,result=ok,memo=skip?'遮挡':'',negative=false) => {
      for (const [field,value] of Object.entries({Date:date,Context:'QA',OK:ok,Result:result,Total:total,Skip:skip,Memo:memo})) {
        await loc('#gp4'+field).fill(String(value));
      }
      await loc('#gp4Submit').click();
      const error = await read('#gp4FormError');
      if (negative) return error;
      if (error) throw new Error(error);
    };
    await addRow('2025-04-01',2,4,0,'','',true);
    const missing=await loc('#gp4Result').evaluate(el=>el.validity.valueMissing);
    const missingReason=await addRow('2025-04-01',2,4,1,1,'',true);
    const tooMany=await addRow('2025-04-01',2,4,0,5,'',true);
    record('TEST-QA-26',missing && /排除原因/.test(missingReason) && /大于/.test(tooMany) && await loc('#gp4Stats').isHidden(),{missing,missingReason,tooMany});
    await addRow('2025-04-01',2,4,0,4);
    await addRow('2025-04-01',3,6,0);
    await addRow('2025-04-02',0,0,9);
    await addRow('2025-04-03',8,10,0);
    const stats = await read('#gp4Stats');
    const advice = await read('#gp4Advice');
    record('TEST-QA-11', /5 \/ 10/.test(stats) && /8 \/ 10/.test(stats) && /机会偏少/.test(advice), {stats,advice});
    record('TEST-QA-12', !/比首次[高低]|较首次\s*[+-]/.test(stats+advice) && !await loc('#gp4Stats .gp4Rise').count(),
      {stats,advice});
    await addRow('2025-04-04',9,9,0,4);
    const low = await read('#gp4Advice');
    const lowStats=await read('#gp4Stats');
    await addRow('2025-04-04',0,1,0);
    const high = await read('#gp4Advice');
    record('TEST-QA-13', /机会偏少/.test(low) && !/机会偏少/.test(high) && /40 个百分点/.test(high), {low,high});
    record('TEST-QA-27', /结果 7 \/ 10/.test(stats) && /动作达标率增加 40 个百分点/.test(high) &&
      /结果达标率减少 30 个百分点/.test(high) && !/增加|减少|百分点|%/.test(low+lowStats),{lowStats,high});
    await loc('#gp4Kinds [data-kind=play]').click();
    record('TEST-QA-14', await loc('#gp4Stats').isHidden() && /训练成绩不能代替比赛结果/.test(await read('#gp4Advice')),await read('#gp4Advice'));
    await open('localhub');
    await action('pause');
    await action('power');
    await action('power');
    record('TEST-QA-15', /手动暂停/.test(await read('#localhub .rvHero')) && await loc('[data-rv=next]').isDisabled(),
      await read('#localhub .rvHero'));
    const steps=async (...items)=>{for(const id of items)await action(id)};
    await steps('pause','damage');
    const gap60=await read('#localhub .rvHero');
    await action('repair');
    const repair60=await read('#localhub .rvHero');
    record('TEST-QA-40',/59 \/ 195/.test(gap60)&&/100 \/ 195/.test(repair60)&&/13:20/.test(repair60),{gap60,repair60});
    await steps('watch','dismiss');
    const off=await loc('[data-rv=add]').isDisabled();
    await steps('watch','applyWatch','add','tick');
    const waiting=!await loc('[data-rv=enqueue]').count();
    await steps('tick','diskFull');
    const full=await read('#rvDialog');
    await steps('retryAdd','enqueue','add');
    const duplicate=await read('#rvDialog');
    await action('dismiss');
    record('TEST-QA-41',off&&waiting&&/空间不足/.test(full)&&/内容重复/.test(duplicate),{off,waiting,full,duplicate});
    await action('backup');
    await loc('#rvMissing').check();
    await steps('pack','historyOnly');
    const partial=/引用原片需要重连/.test(await read('#localhub'));
    await action('backup');
    await loc('#rvCorrupt').check();
    await action('pack');
    const corrupted=await read('#rvDialog');
    await action('dismiss');
    record('TEST-QA-42',partial&&/校验失败/.test(corrupted)&&/引用原片需要重连/.test(await read('#localhub')),{partial,corrupted});
    await action('purge');
    await loc('#rvBusy').check();
    await action('clean');
    const cleared=await read('#rvAlert');
    record('TEST-QA-43',/释放 220 MB.*跳过使用中的 640 MB/.test(cleared),cleared);
    await steps('rerun','build');
    const blockedAdopt=!await loc('[data-rv=adopt]').count();
    await steps('rebind','dismiss');
    const chosen=async ()=>(await read('#localhub')).match(/采用分析 R[12]/)?.[0];
    const versions=[await chosen()];
    await steps('rerun','rebind','adopt');
    versions.push(await chosen());
    await steps('rerun','adopt');
    versions.push(await chosen());
    record('TEST-QA-44',blockedAdopt&&versions.join(',')==='采用分析 R1,采用分析 R2,采用分析 R1',{blockedAdopt,versions});
    await open('memory');
    await action('seen0');
    const one=await loc('[data-rv=plan]').isDisabled();
    await steps('pick1','seen1','plan');
    const both=/已锁定/.test(await read('#memory'));
    await loc('#rvActor').selectOption('1');
    const isolated=await loc('[data-rv=plan]').isDisabled();
    record('TEST-QA-45',one&&both&&isolated,{one,both,isolated});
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
    const prevSrc=await loc('#wsVideo').evaluate(v=>v.currentSrc);
    await loc('#videoInput').setInputFiles({name:'synthetic.mp4',mimeType:'video/mp4',buffer:swapped});
    await page.waitForFunction(src=>document.querySelector('#wsVideo').currentSrc!==src && document.querySelector('#wsVideo').videoWidth>0,prevSrc);
    await page.waitForFunction(() => /快速抽样完成/.test(document.querySelector('#wsStatus').innerText), null,{timeout:60000});
    const prior = report.dialogs.length;
    dismissOnce=true;
    const data = await restore('before.json');
    record('TEST-QA-18', /已取消/.test(data) && prior<report.dialogs.length && /指纹/.test(report.dialogs.at(-1)) && !await loc('#wsMarks details').count(), {
      distinct:!swapped.equals(fs.readFileSync(synthetic)),sameSize:swapped.length===before.size,
      equalDuration:await loc('#wsVideo').evaluate((v,d)=>v.duration===d,before.duration),
      confirmation:prior<report.dialogs.length,data
    });
    const held=await restore('before.json');
    const review=await download('unverified.json');
    record('TEST-QA-28',/^已恢复 2/.test(held)&&review.marks.every(m=>m.review) && !/1 得/.test(await read('#wsSummary')),{held,review:review.marks.map(m=>m.review)});
    await loc('#wsUndoMark').click();
    record('TEST-QA-29',!await loc('#wsMarks details').count(),await read('#wsReadMsg'));
    // Consume actual exported demo fixtures, independently reconstruct scores.
    const csv = [];
    let unique=true, cumulative=true, mistakes=true, sorted=true;
    const rankingCounterexamples = [];
    let tieCount=0;
    const tieFailures=[];
    for (const mode of [0,1]) {
      await open('capture');
      await loc('#mxModes button').nth(mode).click();
      await open('match');
      for (const player of mode ? [0,1,2,3] : [0,2]) {
        await loc('#mxPick').selectOption(String(player));
        await pace();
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
        const ranking=await loc('#mxWeak button').evaluateAll(buttons=>buttons.map(b=>{
          const [bad,n]=b.children[1].textContent.split('/').map(Number);
          return {bad,n,name:b.children[0].textContent};
        }));
        for(const [index,row] of ranking.entries()) {
          const prev=ranking[index-1];
          if(!prev || (row.n>=6)!==(prev.n>=6) || prev.bad*row.n!==row.bad*prev.n)continue;
          tieCount++;
          if(row.bad>prev.bad||row.bad===prev.bad&&(row.n>prev.n||row.n===prev.n&&row.name.localeCompare(prev.name,'zh-CN')<0))
            tieFailures.push({mode,player,prev,row});
        }
        const sizes=await loc('#mxWeak button').evaluateAll(buttons=>buttons.map(b=>Number(b.children[1].textContent.split('/').at(-1))));
        if (sizes.some((size,i)=>size<6 && sizes.slice(i+1).some(n=>n>=6))) {
          sorted=false;
          rankingCounterexamples.push({mode,player,sizes});
        }
      }
    }
    record('TEST-QA-19',unique && cumulative && mistakes,csv);
    record('TEST-QA-20',sorted,rankingCounterexamples);
    record('TEST-QA-46',tieCount>0&&!tieFailures.length,{tieCount,tieFailures});
    await open('reconcile');
    const initial = await download('initial.json','#rfExport');
    const dirtyDialogs=report.dialogs.length;
    await loc('#rfNext').click();
    const clean=await loc('#rfSave').isDisabled();
    await loc('#rfNext').click();
    record('TEST-QA-30',clean && report.dialogs.length===dirtyDialogs && initial.rows.filter(r=>r.decision==='pending').every(r=>r.person==='unknown'),{
      clean,dialogCount:report.dialogs.length-dirtyDialogs,pendingPersons:initial.rows.filter(r=>r.decision==='pending').map(r=>r.person)
    });
    const selectEvent=async k=>loc('#rfRibbon [data-event="'+k+'"]').click();
    const resolvePoint=async (n,decision,person='unknown',cause='unknown')=>{
      await selectEvent(n);
      await loc('#rfDecision').selectOption(decision);
      if (['A','B'].includes(decision)) await loc('#rfPerson').selectOption(person);
      if (cause!=='unknown') await loc('#rfCause').selectOption(cause);
      await loc('#rfSave').click();
    };
    await selectEvent(27);
    await loc('#rfCamera').selectOption('side');
    const evidence=await read('#rfEvidence');
    await resolvePoint(27,'B','A2','shared');
    const first=await download('first.json','#rfExport');
    await resolvePoint(36,'A');
    const final=await download('final.json','#rfExport');
    record('TEST-QA-31',initial.count===37 && initial.missing===2 && initial.pending===2 &&
      first.count===38 && first.responsibility.shared===1 && first.responsibility.A2===0 && /A2/.test(evidence) &&
      final.score==='21∶18' && final.count===39 && final.status==='本局比分对平' && new Set(final.rows.map(r=>r.id)).size===39,
      {before:initial.gap,first:first.gap,evidence,cause:first.responsibility,after:final.gap,status:final.status});
    const decisions=[];
    for (const d of ['let','training','replay','pending']) {
      await resolvePoint(27,d);
      const adjusted=await download(d+'.json','#rfExport');
      await loc('#rfUndo').click();
      decisions.push({d,count:adjusted.count,shared:adjusted.responsibility.shared,undo:await read('#rfScore')});
    }
    record('TEST-QA-32',decisions.every(x=>x.count===38 && !x.shared && x.undo==='21∶18'),decisions);
    await selectEvent(1);
    const normal=await read('#rfOwner');
    await loc('#rfFine').check();
    const fine=await read('#rfOwner');
    await loc('#rfPerson').selectOption('A2');
    await loc('#rfSave').click();
    const manual=await read('#rfOwner');
    record('TEST-QA-33',/后段/.test(normal)&&/精扫/.test(fine)&&/人工/.test(manual)&&await read('#rfScore')==='21∶18',{normal,fine,manual});
    await loc('#rfStart').selectOption('mid');
    const mid=await download('mid.json','#rfExport');
    await loc('#rfStart').selectOption('unknown');
    const unknown=await download('unknown.json','#rfExport');
    record('TEST-QA-34',mid.start==='13∶11' && mid.count===15 && mid.score==='21∶18' && /局中/.test(mid.status) &&
      unknown.score==='—' && /起分/.test(unknown.status),{mid:mid.gap,status:mid.status,unknown:unknown.gap});
    await loc('#rfCheck > summary').click();
    const rules=[];
    for (const [rule,a,b,end] of [['21',21,20,false],['21',22,20,true],['21',30,29,true],['15',15,14,false],['15',16,14,true],['15',21,20,true]]) {
      await loc('#rfRule').selectOption(rule);
      await loc('#rfLeft').fill(String(a));
      await loc('#rfRight').fill(String(b));
      rules.push({rule,a,b,end,label:await read('#rfCheckResult')});
    }
    record('TEST-QA-35',rules.every(x=>x.label===(x.end?'本局结束':'继续比赛')),rules);
    await open('workspace');
    const long = path.join(dir,'window.mp4');
    execFileSync('ffmpeg', ['-hide_banner','-v','error','-nostdin','-n','-f','lavfi','-i',
      'testsrc2=size=320x180:rate=20:duration=20','-an','-c:v','libx264','-pix_fmt','yuv420p','-g','10',long]);
    await loc('#videoInput').setInputFiles(long);
    await page.waitForFunction(()=>document.querySelector('#wsVideo').duration===20 && /快速抽样完成/.test(document.querySelector('#wsStatus').textContent), null,{timeout:60000});
    for (const time of [1,10,19]) await mark(time,'待复查',true);
    const clips=await download('clips.json');
    const ranges=clips.marks.map(m=>[m.t,m.start,m.end]);
    record('TEST-QA-36',JSON.stringify(ranges)==='[[1,0,4],[10,2,13],[19,11,20]]',ranges);
    const middle=loc('#wsMarks details').nth(1);
    await middle.locator('summary').click();
    await middle.locator('input').first().fill('6');
    await middle.getByRole('button',{name:'取消编辑'}).click();
    const cancelledClip=(await download('cancelClip.json')).marks[1];
    await middle.locator('summary').click();
    await middle.locator('input').first().fill('11');
    await middle.getByRole('button',{name:'保存区间'}).click();
    const invalidRange=await read('#wsReadMsg');
    await middle.locator('input').first().fill('3');
    await middle.locator('input').last().fill('12.5');
    await middle.locator('select').selectOption('好球');
    await middle.getByRole('button',{name:'保存区间'}).click();
    const edited=(await download('editClip.json')).marks[1];
    record('TEST-QA-37',cancelledClip.start===2 && /包含标记/.test(invalidRange) && edited.start===3 && edited.end===12.5 && edited.tag==='好球',
      {cancelledStart:cancelledClip.start,invalidRange,edited});
    const playClip=async (mode,button,expected,finish)=>{
      await loc('#wsWindow').selectOption(mode);
      await loc('#wsPlayClips').click();
      if (button) await loc('#wsNextClip').click();
      const video=loc('#wsVideo');
      await page.waitForFunction(t=>{const v=document.querySelector('#wsVideo');return !v.seeking && !v.paused && v.currentTime>=t},expected);
      const start=await video.evaluate(v=>v.currentTime);
      if (finish) {
        await video.evaluate((v,t)=>{v.currentTime=t-0.25},finish);
        await page.waitForFunction(()=>document.querySelector('#wsPlaying').hidden && document.querySelector('#wsVideo').paused);
      }
      const stop=await video.evaluate(v=>v.currentTime);
      if (!finish) await loc('#wsHalt').click();
      return {mode,start,expected,finish,stop};
    };
    const plays=[];
    for (const [mode,starts] of [['quick',[0,6,15]],['rally',[0,3,11]]]) {
      await loc('#wsFilter').selectOption('全部');
      await loc('#wsWindow').selectOption(mode);
      for(const [i,expected] of starts.entries()) {
        await loc(i?'#wsNextClip':'#wsPlayClips').click();
        await page.waitForFunction(t=>{const v=document.querySelector('#wsVideo');return !v.seeking && !v.paused && v.currentTime>=t},expected);
        plays.push({mode,expected,start:await loc('#wsVideo').evaluate(v=>v.currentTime)});
      }
      await loc('#wsHalt').click();
    }
    await loc('#wsFilter').selectOption('好球');
    plays.push(await playClip('quick',false,6,12));
    plays.push(await playClip('rally',false,3,12.5));
    const afterPlay=await download('afterPlay.json');
    record('TEST-QA-38',plays.every(p=>p.start>=p.expected&&p.start-p.expected<0.4&&(!p.finish||p.stop>=p.finish&&p.stop-p.finish<0.4)) &&
      JSON.stringify(afterPlay.marks[1])===JSON.stringify(edited),plays);
    await setClass(0,'1');await setClass(1,'3');await setClass(2,'0');
    const unknownVerdict=await read('#wsVerdict');
    const pendingCount=await read('#wsCounts');
    await loc('#wsSections button').first().click();await loc('#wsQueue').click();
    const queuedUnknown=await activeRow();
    await setClass(2,'4');
    const confirmed=await read('#wsVerdict');
    const noQueue=!await loc('#wsQueue').count();
    await setClass(1,'0');await loc('#wsSections button').last().click();await loc('#wsQueue').click();
    const afterSkip=await activeRow();
    record('TEST-QA-51',/待核/.test(unknownVerdict)&&/1 段待确认/.test(pendingCount)&&queuedUnknown===2&&
      /已确认混合/.test(confirmed)&&noQueue&&afterSkip===1,{unknownVerdict,pendingCount,queuedUnknown,confirmed,noQueue,afterSkip});
    await open('compare');
    for(const side of ['A','B']){
      await loc('#cp4Side'+side+' [data-k=file]').setInputFiles(synthetic);
      await loc('#cp4Side'+side+' [data-k=pin]').click();
    }
    await loc('[data-cp4mode=line]').click();
    const canvases=loc('#cp4Grid canvas');
    const drawn=()=>canvases.evaluateAll(items=>items.map(c=>{
      const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
      let n=0;for(let i=3;i<d.length;i+=4)if(d[i])n++;
      return n;
    }));
    await canvases.first().click({position:{x:110,y:100}});
    await canvases.first().click({position:{x:210,y:190}});
    await canvases.last().click({position:{x:160,y:140}});
    const shapes=await drawn();
    dismissOnce=true;await loc('#cp4Clear').click();
    const clearPrompt=report.dialogs.at(-1);
    const kept=await drawn();
    await loc('#cp4Clear').click();
    const clearedBoth=await drawn();
    const pins=await loc('#cp4Grid [data-k=goto]').evaluateAll(els=>els.filter(el=>!el.disabled).length);
    record('TEST-QA-52',/A、B.*未完成.*无法撤销/.test(clearPrompt)&&shapes.length===2&&shapes.every(n=>n>0)&&pins===2&&
      JSON.stringify(shapes)===JSON.stringify(kept)&&clearedBoth.every(n=>!n)&&await loc('#cp4Clear').isDisabled(),
      {shapes,clearPrompt,kept,clearedBoth,pins});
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
