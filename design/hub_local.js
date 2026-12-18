const popup=by('rvDialog')
const profiles=()=>[['',''],['http://127.0.0.1:11434/v1','qwen3.5:9b'],['https://api.deepseek.com','deepseek-flash'],['https://example.invalid/v1','demo-model']]
const state=()=>({
 watch:false,configured:false,folder:0,copy:0,quality:0,open:true,progress:100,manual:false,ended:false,gap:false,
 added:null,revision:1,backup:null,cache:[80,640,140],busy:false,days:2,newVersion:false,chosen:1,resolved:false,
 actor:0,training:false,extra:false,repeat:[false,false,false,false],pick:0,plan:false,plans:[false,false],
 privacy:true,selected:0,active:0,profiles:profiles(),keys:[true,true,true,true],config:0,sent:'',cause:''
})
let s=state(),notice,lastFocus,checks=0,preview=0
function toast(t){
 clearTimeout(notice)
 by('rvAlert').textContent=t
 by('rvAlert').hidden=false
 notice=setTimeout(()=>by('rvAlert').hidden=true,3800)
}
function modal(h,content,ok,t='确认模拟'){
 if(!popup.open)lastFocus=document.activeElement
 popup.innerHTML=`<div class="rvRow"><h3 id="rvDlgTitle" tabindex="-1">${h}</h3><span class="rvChip">模拟</span></div>${content}<div class="rvActions">${btn('dismiss',ok?'取消':'关闭')+(ok?btn(ok,t,'rvDark'):'')}</div>`
 if(!popup.open)popup.showModal()
 by('rvDlgTitle').focus()
}
function close(){
 if(popup.open)popup.close()
 restoreFocus(lastFocus)
}
const folders=['待分析','球馆录像 / 周六对抗','训练日记 / 多球练习'],periods=[1,3,7,14,30,0],storage=['托管副本','外部引用']
const stamp=n=>String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0')
const meter=p=>`<div class="rvMeter" aria-label="${Math.round(p)}%"><span style="width:${p}%"></span></div>`
const cacheNames=['缩略图','过期预览','临时帧']
const eligible=()=>s.cache.map((mb,i)=>[7,14,30][i]>=periods[s.days]&&!(i===1&&s.busy)?mb:0)
const total=list=>list.reduce((a,b)=>a+b,0)
const refs=()=>1+Number(s.added?.store==='外部引用')
const usage=()=>s.configured?'监控已暂停，已入库任务不受影响':'尚未开启。先选择目录并核对空间。'
function hub(){
 const done=s.progress===195,stopped=!s.open,committed=s.gap?59:s.progress
 const label=done?'已完成':s.ended?'已结束':s.manual?'手动暂停':s.gap?'检查点待修复':stopped?'已保存断点':'分析中'
 const free=total(eligible()), frozen=stopped||s.manual||s.gap
 const saved=s.backup
 const active=done||s.ended
 html('localhub',heading('LOCAL STUDIO · 模拟','本机管理','用示例文件体验异常与恢复。不会扫描目录、修改文件或创建后台任务。',`<div class="rvActions">${btn('power',stopped?'模拟重新启动':'模拟退出','rvDark')}${link('models','模型与隐私')}</div>`)+`
 <div class="rvGrid"><div class="rvStack">
  <div class="rvHero">
   <div class="rvRow"><span class="rvLabel">L02　/　${label}</span><small>标准扫描 · 8 秒 / 段</small></div>
   <h3>周三晚场 · 单打对抗</h3>
   <div class="rvRow"><div class="rvValue">${Math.floor(committed/195*100)}%</div><p>${stamp(committed*8)} / 26:00　·　${committed} / 195 段</p></div>
   ${meter(committed/195*100)}
   <p>${done?'全部片段已提交，12 条人工标记已保留。':s.ended?'任务已结束。重启不会续算，已完成片段和人工标记仍可查看。':s.gap?'第 60 段校验失败，已保留后续有效段。可仅补算这一段。':s.manual?'你主动暂停了任务，重启后仍需点击继续。':stopped?'已退出。重新启动后从 '+stamp(committed*8)+' 继续，已完成片段无需重复分析。':'下一段从 '+stamp(committed*8)+' 开始。点“模拟退出”可体验断点恢复。'}</p>
   <div class="rvActions">${active?btn('again','重新体验断点','rvBright',stopped):s.gap?btn('repair','模拟补算第 60 段','rvBright',stopped):btn('pause',s.manual?'继续分析':'暂停任务','rvBright',stopped)+btn('next','推进 1 段','rvGhost',frozen)+btn('finish','模拟完成','rvGhost',frozen)+btn('end','结束任务','rvGhost',stopped)}</div>
  </div>
  <div class="rvPane"><div class="rvRow"><h3>分析队列</h3>${btn('add','＋ 放入示例录像','',stopped||!s.watch)}</div>
   <div class="rvLine"><div><strong>周三晚场 · 单打对抗</strong><p>26:00　·　连续检查点 ${stamp(committed*8)}</p></div><span class="rvChip">${label}</span></div>
   ${active?'':btn('damage','模拟第 60 段损坏','',frozen)}
   ${s.added?`<hr><div class="rvLine"><div><strong>周日多球 · 轮换练习</strong><p>12:08　·　${s.added.store}　·　${s.added.mode}扫描</p></div><span class="rvChip">${s.added.done?'已完成':!active?'等待前一项':stopped?'已保存断点':'分析中'}</span></div>${!s.added.done&&active?btn('endAdded','模拟完成训练录像','',stopped):''}`:''}
   <hr><div class="rvLine"><div><strong>周六对抗 · 吊上网</strong><p>18:40　·　采用分析 R${s.chosen}　·　12 次已核机会</p></div><span class="rvChip">${s.newVersion&&!s.resolved?'R2 待核':'已完成'}</span></div>
   <div class="rvActions">${btn('rerun',s.newVersion?'对比分析版本':'重新分析','',stopped)}${link('memory','看个人技术记忆')}</div>
   <div class="rvHint">L05　${s.newVersion&&!s.resolved?'重算拆分了一个已确认的回合。核对前沿用 R1。':'保留人工判定。每场只统计采用的版本。'}</div>
  </div>
 </div>
 <div class="rvStack">
  <div class="rvPane"><div class="rvLine"><div><span class="rvLabel">L01　/　自动入库</span><h3>自动分析文件夹</h3></div>${toggle('watch',s.watch,'自动分析文件夹')}</div>
   <p>${s.watch?(stopped?'已退出，重启后补扫':'正在监控示例目录，可在分析队列放入示例录像。'):usage()}</p>
   <div class="rvHint">${folders[s.folder]}　/　${storage[s.copy]}　/　${s.quality?'精细':'标准'}扫描</div>
   <small>仅在写入稳定、视频可读且内容指纹确认后入库。重名或换名都按内容核对。</small>
   <div>${btn('watchSettings','设置监控目录','',stopped)}</div>
  </div>
  <div class="rvPane"><div class="rvRow"><h3>迁移个人档案</h3><span class="rvTag">L03</span></div>
   <p>档案 #${s.revision} · ${3+Number(!!s.added)-refs()} 段托管原片、${refs()} 段外部引用。退出后可直接复制「羽迹数据」。</p>
   <div>${btn('backup','一键迁移','rvDark',stopped)}</div>
   ${saved?`<div class="${saved.rev===s.revision?'rvHint':'rvCaution'}">${saved.rev===s.revision?'上次快照':'旧快照，当前档案有变更'} · 档案 #${saved.rev} / R${saved.version}<br>${saved.result}。仅模拟校验，未生成文件。</div>`:''}
  </div>
  <div class="rvPane"><div class="rvRow"><h3>智能缓存清理</h3><span class="rvTag">L04</span></div>
   <div class="rvRow"><strong class="rvValue">${free} MB</strong><small>可释放 · 按最近使用时间计算</small></div>
   <div class="rvActions"><select id="rvDays" aria-label="自动清理周期" ${stopped?'disabled':''}>${option(periods.map(x=>x?'保留 '+x+' 天':'仅手动'),s.days)}</select>${btn('purge','查看清理项','',!free||stopped)}</div>
   ${s.busy?`<p>预览 640 MB 新增占用，已跳过。</p>${btn('release','模拟关闭播放器','',stopped)}`:''}
  </div>
 </div></div>`+footer('L01 – L05','archive','jobs'))
 by('localhub').querySelector('[data-rv=watch]').disabled=stopped
}
function watchSetup(){
 modal('预览监控目录',`<p>只扫当前层，跳过临时、隐藏、链接、网络、档案和缓存目录。</p>
 <label class="rvField">示例文件夹<select id="rvFolder">${option(folders,s.folder)}</select></label>
 <label class="rvField">原片管理<select id="rvCopy">${option(['托管副本 · 来源保留','外部引用 · 迁移时重连'],s.copy)}</select></label>
 <label class="rvField">新录像的扫描档位<select id="rvQuality">${option(['标准 · 先看全场','精细 · 补充动作证据'],s.quality)}</select></label>
 <div class="rvHint" id="rvWatchCost" role="status"></div>`,'applyWatch',s.watch?'应用到新录像':'确认开启监控')
 const cost=()=>{by('rvWatchCost').textContent='模拟放入 1 段 1.2 GB 原片。'+(+by('rvCopy').value?'仅保存引用。':'副本需额外 1.2 GB。')+'另需预留分析空间。'}
 by('rvCopy').onchange=cost;cost()
}
function addStep(){
 const ready=checks===2
 modal(ready?'写入稳定，等待入库':'等待写完',`<div class="rvHint">${folders[s.folder]} / 周日多球.mp4</div>
 <p>每 3 秒核对大小和修改时间，连续稳定 ${checks} / 2 个间隔。</p>
 <p>${ready?'视频流和尾帧可读，SHA-256 无重复。提交前再核对来源。':'未写完的录像不进入分析队列。'}</p>
 <p>时长 12:08，${storage[s.copy]}。${s.copy?'仅保留引用和分析档案。':'副本需要 1.2 GB。'}</p>
 ${ready?btn('diskFull','模拟空间不足'):''}`,ready?'enqueue':'tick',ready?'模拟自动入队':'模拟稳定 3 秒')
}
function backup(){
 preview=s.revision
 modal('预览迁移范围',`<p>档案 #${preview} · 提交当前片段后暂停写入。含托管原片、版本、检查点、技术记忆与修订。排除密钥、本机路径和缓存。非空目标另建档案。</p>
 <label><input type="checkbox" id="rvInclude" checked> 一起携带 ${refs()} 段引用原片</label>
 <div class="rvHint" id="rvFootprint" role="status"></div>
 <p>不带引用原片时，仅保留对应历史。重新关联并核对内容指纹后才能回放或重算。</p>
 <p><label><input type="checkbox" id="rvMissing"> 模拟引用原片缺失</label><br>
 <label><input type="checkbox" id="rvCorrupt"> 模拟快照校验失败</label></p>`,'pack','模拟生成迁移包')
 const cost=()=>{by('rvFootprint').textContent='预计快照 '+(5.2+(s.added&&s.added.store===storage[0]?1.2:0)+(by('rvInclude').checked?2.4+1.2*(refs()-1):0)).toFixed(1)+' GB，示例目标盘可用 18 GB。另需预留临时空间。'}
 by('rvInclude').onchange=cost;cost()
}
function compareVersions(rebind=false){
 const confirmed=s.resolved||rebind
 modal('对比周六对抗的分析版本',`<div class="rvStats"><div class="rvStat"><small>R1 · 原模型</small><strong>10 段候选</strong>标准扫描</div><div class="rvStat"><small>R2 · 新模型</small><strong>11 段候选</strong>精细扫描</div></div>
 <p>第 1 局 #08 · 04:32　R2 将同一回合拆分为两段。人工已核为本人参与、本方失分。</p>
 <div class="${confirmed?'rvHint':'rvCaution'}">${confirmed?'两段绑定同一回合，计 1 分。':'请核对是否同一回合。未确认前保留 R1，不纳入 R2。'}</div>
 <p>当前采用 R${s.chosen}。切换保留 12 次人工确认，旧版和人工记录可查。取消不切换。</p>`,confirmed?'adopt':'rebind',confirmed?'切换到 R'+(3-s.chosen):'确认同一回合，预览重绑')
}
function localAction(c){
 switch(c){
 case 'power':
  s.open=!s.open
  toast(!s.open?'模拟退出完成，已保存有效片段':s.manual?'手动暂停已保留':s.ended?'已结束任务保持原状':s.gap?'校验异常，需修复断点':s.progress===195?'已恢复已完成的任务':'从 '+stamp(s.progress*8)+' 恢复模拟分析')
  break
 case 'again':s.progress=100;s.ended=false;s.manual=false;s.revision++;toast('已重置本段模拟进度');break
 case 'pause':s.manual=!s.manual;s.revision++;toast(s.manual?'已手动暂停':'已继续分析');break
 case 'next':s.progress++;s.revision++;break
 case 'finish':s.progress=195;s.revision++;toast('分析已完成，人工标记保持不变');break
 case 'damage':s.gap=true;s.revision++;break
 case 'repair':s.gap=false;s.revision++;toast('第 60 段已修复，复用后续有效段');break
 case 'end':return modal('结束本次分析？','<p>结束后不再续算，已完成片段、断点与人工记录保留。若要稍后继续，请取消并选择暂停。</p>','endNow','确认结束')
 case 'endNow':close();s.ended=true;s.manual=false;s.revision++;break
 case 'watch':if(!s.watch)return watchSetup();s.watch=false;toast('监控已暂停，入库任务不受影响');break
 case 'watchSettings':return watchSetup()
 case 'applyWatch':s.folder=+by('rvFolder').value;s.copy=+by('rvCopy').value;s.quality=+by('rvQuality').value;s.watch=true;s.configured=true;close();toast('示例监控已开启，旧档案不变');break
 case 'add':
  if(s.added)return modal('内容重复，已跳过','<p>周日多球已入库。内容指纹相同，不重复排队。</p>')
  checks=0;return addStep()
 case 'tick':checks++;return addStep()
 case 'diskFull':return modal('空间不足，暂停入库','<p>示例磁盘剩余 0 MB。保留来源和已完成记录，请释放空间后重试。</p>','retryAdd','模拟释放空间并重试')
 case 'retryAdd':return addStep()
 case 'enqueue':close();s.added={store:storage[s.copy],mode:s.quality?'精细':'标准',done:false};s.revision++;toast('已入队，再次放入可测试去重');break
 case 'endAdded':s.added.done=true;s.revision++;break
 case 'backup':case 'previewAgain':return backup()
 case 'pack':case 'historyOnly':{
  const full=c==='pack'&&by('rvInclude').checked
  if(preview!==s.revision)return modal('档案已变化','<p>请重新核对快照范围。</p>','previewAgain','重新预览')
  if(c==='pack'&&by('rvCorrupt').checked)return modal('快照校验失败','<p>未生成新包，原档案和上次快照保留。请重新预览后重试。</p>','previewAgain','重新预览')
  if(full&&by('rvMissing').checked)return modal('引用原片缺失','<p>未生成完整快照。可携带托管原片与全部历史，引用原片留待重新关联。</p>'+btn('previewAgain','模拟找回并重新预览'),'historyOnly','不携带引用原片')
  s.backup={rev:s.revision,version:s.chosen,result:full?'完整快照校验通过，含所有原片':'档案快照校验通过，引用原片需要重连'}
  close();toast(s.backup.result);break
 }
 case 'purge':{
  const list=eligible()
  return modal('确认缓存清单',`<div class="rvHint">${list.map((v,i)=>v?cacheNames[i]+' '+v+' MB':'').filter(Boolean).join(' · ')}</div>
  <p>预计可释放 ${total(list)} MB，已跳过占用、锁定和未知文件。提交前复查，原片、检查点、人工标记与正式结果不受影响。</p>
  ${list[1]?'<label><input type="checkbox" id="rvBusy"> 模拟播放器开始占用 640 MB 预览</label>':''}`,'clean','模拟清理')
 }
 case 'clean':{
  if(by('rvBusy')?.checked)s.busy=true
  const list=eligible();s.cache=s.cache.map((v,i)=>v-list[i])
  close();toast('已模拟释放 '+total(list)+' MB'+(s.busy?'，跳过使用中的 640 MB 预览':''));break
 }
 case 'release':s.busy=false;toast('预览已解除占用，请重新核对清单');break
 case 'rerun':
  if(s.newVersion)return compareVersions()
  return modal('重新分析周六对抗','<p>用新视觉模型精细重算，保留 R1。比较并解决冲突后才能决定是否采用。只换教练无需重算。</p>','build','模拟完成新分析')
 case 'build':s.newVersion=true;s.revision++;hub();return compareVersions()
 case 'rebind':return compareVersions(true)
 case 'adopt':s.resolved=true;s.chosen=3-s.chosen;s.revision++;close();toast('已采用 R'+s.chosen+'，仅统计一次');break
 default:return false
 }
 hub()
}
