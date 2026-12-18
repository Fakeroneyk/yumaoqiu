'use strict'
const {chromium}=require('playwright')
const fs=require('node:fs')
const {pathToFileURL}=require('node:url')
const {execFileSync}=require('node:child_process')
const path=require('node:path')
const assert=require('node:assert/strict')
const root=path.resolve(__dirname,'..'), folder=path.join(root,'out','v1.1')
const url=kind=>pathToFileURL(path.join(folder,'羽迹-v1.1-'+kind+'.html')).href
const scratch=path.join(root,'.local','design-test')
fs.mkdirSync(scratch,{recursive:true})
const dir=fs.mkdtempSync(path.join(scratch,'run-'))
const video=path.join(dir,'demo.mp4')
let tests=0
function check(msg,v){
 assert.ok(v,msg);console.log(++tests,msg)
}
async function main(){
 execFileSync('ffmpeg',['-nostdin','-v','error','-f','lavfi','-i','testsrc2=s=320x180:r=20:d=20','-an','-c:v','libx264','-g','10',video])
 const browser=await chromium.launch({headless:true,channel:'chrome',args:['--disable-background-networking','--disable-sync','--disable-component-update']})
 try{
 const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1366,height:900}})
 const errors=[],network=[]
 await ctx.route(/^https?:/i,r=>{network.push(r.request().url());return r.abort()})
 const page=await ctx.newPage()
 page.setDefaultTimeout(5000)
 page.on('pageerror',e=>{errors.push(e.message);console.error(e.message)})
 let consent=true, dialogs=[]
 page.on('dialog',async d=>{dialogs.push(d.message());await (consent?d.accept():d.dismiss())})
 const $=q=>page.locator(q), txt=q=>$(q).innerText(), click=q=>$(q).click()
 const tab=async id=>{await click('#vNav a[href="#'+id+'"]');await $('#'+id).waitFor({state:'visible'})}
 for(const kind of ['产品设计','技术设计','交互Demo']){
   await page.goto(url(kind))
   check(kind+' 标题与版本',/v1.1.*复审/.test(await page.title()))
   check(kind+' 无重复 ID',await page.evaluate(()=>{const ids=Array.from(document.querySelectorAll('[id]'),e=>e.id);return ids.length===new Set(ids).size}))
   if(kind==='技术设计'){
     check('技术页 16 个编号',await $('tr[id]').count()===16)
     check('73 项分档',await $('details summary .mono').count()===73)
     continue
   }
   const ids=await $('#vNav a').evaluateAll(a=>a.map(x=>x.hash.slice(1)))
   for(const id of ids)await tab(id)
   check(kind+' 可切换全部 '+ids.length+' 个页面',errors.length===0)
   await tab('practice')
   await tab('review')
   await $('#judge button').last().click()
   await tab('practice')
   check('T31 基线不足禁止宣称达标',/还差/.test(await txt('#advice')))
   await tab('library')
   check('技术等级与证据',/T01/.test(await txt('#clDetail'))&&/取证要求/.test(await txt('#clDetail')))
   if(kind==='产品设计'){
     await tab('rules11')
     check('16 条验收标准',await $('.rlCheck').count()===16)
   }
 }
 await tab('workspace')
 await $('#videoInput').setInputFiles({name:'invalid.mp4',mimeType:'video/mp4',buffer:Buffer.from('broken')})
 await page.waitForFunction(()=>document.querySelector('#wsError').textContent.includes('不能读取'))
 check('空库解码错误不可落标或恢复',await $('#wsAdd').isDisabled()&&await $('#wsRead').isDisabled())
 await $('#videoInput').setInputFiles(video)
 await page.waitForFunction(()=>/快速抽样完成|分析未完成/.test(document.querySelector('#wsStatus').innerText),null,{timeout:60000})
 check('本地离线人体抽样',/快速抽样完成/.test(await txt('#wsStatus')))
 const scene=$('#wsSections select').first()
 await scene.selectOption('1')
 const mark=async(t,outcome='得分')=>{
   await $('#wsVideo').evaluate((v,t)=>{v.pause();v.currentTime=t},t)
   await page.waitForFunction(t=>{const v=document.querySelector('#wsVideo');return !v.seeking&&Math.abs(v.currentTime-t)<.001},t)
   await $('#wsOutcome').selectOption({label:outcome})
   await click('#wsAdd')
 }
 async function readMarks(){
   const pending=page.waitForEvent('download')
   await click('#wsExport')
   const data=JSON.parse(fs.readFileSync(await (await pending).path(),'utf8'))
   return data.marks
 }
 await mark(5)
 check('已核比赛区间仅展示观察条数',/1 得/.test(await txt('#wsSummary'))&&/未绑定回合/.test(await txt('#wsSummary')))
 await scene.selectOption('3')
 check('改训练撤回得分观察',!/1 得/.test(await txt('#wsSummary')))
 await click('#wsUndoMark')
 check('撤销改判还原',/1 得/.test(await txt('#wsSummary')))
 await mark(5.7,'失分')
 await mark(5.35)
 check('同时冲突两条保留原始标记',/多条/.test(await txt('#wsReadMsg'))&&(await readMarks()).map(m=>m.t).join(',')==='5,5.7')
 await mark(5.8)
 await click('#wsUndoMark')
 check('替换可撤销',(await readMarks()).at(-1).outcome==='失分')
 await $('#wsMarks button').getByText('删除',{exact:true}).first().click()
 await click('#wsUndoMark')
 check('删除后撤销恢复两条',(await readMarks()).length===2)
 await mark(6.15)
 check('恰好 450 毫秒允许独立观察',(await readMarks()).length===3)
 await mark(1,'待复查');await mark(19,'待复查')
 const before=await readMarks()
 check('前 8 后 3，片头片尾裁限',before[0].start===0&&before[0].end===4&&before.at(-1).start===11&&before.at(-1).end===20)
 const row=$('#wsMarks details').last()
 await row.locator('summary').click()
 await row.locator('input').first().fill('6')
 await row.getByText('保存区间').click()
 check('编辑区间和导出一致',(await readMarks()).at(-1).start===6)
 const file={name:'review.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify({file:'demo.mp4',size:fs.statSync(video).size,duration:20,marks:before}))}
 consent=false
 await $('#wsRead').setInputFiles(file)
 await page.waitForFunction(()=>document.querySelector('#wsReadMsg').textContent.includes('取消恢复'))
 check('无哈希先确认，取消不覆盖',dialogs.at(-1).includes('指纹')&&(await readMarks()).at(-1).start===6)
 consent=true
 await $('#wsRead').setInputFiles(file)
 await page.waitForFunction(()=>document.querySelector('#wsReadMsg').textContent.includes('已恢复'))
 check('恢复的标记均待核',(await readMarks()).every(m=>m.review))
 await click('#wsUndoMark')
 check('撤销导入恢复先前边界',(await readMarks()).at(-1).start===6)
 await $('#videoInput').setInputFiles({name:'broken.mp4',mimeType:'video/mp4',buffer:Buffer.from('no')})
 await page.waitForFunction(()=>document.querySelector('#wsError').textContent.includes('不能读取'))
 check('换坏片保留工作区',(await readMarks()).length===5&&(await txt('#wsName'))==='demo.mp4')
 await scene.selectOption('3')
 const teaching=await page.evaluate(()=>window.coachData.map(x=>x.name).filter(n=>window.rallyTier(n)==='仅教学'))
 check('六项教学分类',teaching.length===6)
 for(const name of teaching){
    await $('#wsSkill').selectOption({label:name})
    await mark(3,'练习达标')
 }
 check('教学只留观察，禁止汇总',await $('#wsMarks').getByText(/仅教学，不汇总/).count()===6&&!(await txt('#wsMarks')).includes('100%'))
 await $('#wsSkill').selectOption({label:'吊上网'})
 await mark(4,'练习达标')
 check('教学不影响已核训练观察',(await txt('#wsMarks')).includes('练习达标 1/1'))
 check('页面无异常',!errors.length)
 check('页面无 HTTP 请求',!network.length)
 console.log('PASS',tests)
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
