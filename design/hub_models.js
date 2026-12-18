const loopback=url=>['localhost','127.0.0.1','[::1]'].includes(url.hostname)
const remote=i=>i!==0&&!loopback(new URL(s.profiles[i][0]))
function denial(){
 const i=s.active
 if(!i)return ''
 if(remote(i))return s.privacy?'隐私模式已拦截外部服务':!s.keys[i]?'凭据已失效':''
 if(i===1&&s.profiles[i][0]===profiles()[1][0]&&s.profiles[i][1]===profiles()[1][1])return ''
 return '无法验证该环回服务完全离线'
}
const role=()=>denial()?'本机规则':modelNames[s.active]
const endpoint=i=>s.profiles[i][0].replace(/\/+$/,'').replace(/(?:\/chat\/completions)?$/,'/chat/completions')
let request=null
function models(){
 const i=s.selected,draft=s.profiles[i],reason=denial(),external=remote(s.active)
 const stage=request?.stage
 html('models',heading('MODEL SETTINGS · 模拟','模型与隐私','这里只演示配置和授权。请勿填写真实密钥或私有地址。不会连接任何服务。',link('memory','返回个人技术记忆'))+`
 <div class="rvStack">
  <div class="rvHero"><div class="rvLine"><div><span class="rvLabel">L06　/　隐私模式</span><h3>${s.privacy?'已开启 · 只允许本机处理':'已关闭 · 外发仍需逐次授权'}</h3><p>${s.privacy?'阻止外部 API、云模型、下载和遥测。仅允许已核验离线的本机服务。':'关闭仅改变演示状态，每次外发均需预览。已发出的内容无法保证撤回。'}</p></div>${toggle('privacy',s.privacy,'隐私模式')}</div></div>
  <div class="rvGrid"><div class="rvPane">
   <div class="rvRow"><h3>复盘教练</h3><span class="rvTag">M01　/　选择服务</span></div>
   <div class="rvChooser">${modelNames.map((name,n)=>tab('svc'+n,'<b>'+name+'</b><small>'+['无需模型和密钥','本机离线样例','官方接口 · 可能计费','OpenAI 兼容服务'][n]+'</small>',i===n)).join('')}</div>
   ${i?`<label class="rvField">接口地址<input type="text" autocomplete="off" spellcheck="false" id="rvURL" maxlength="250" value="${esc(draft[0])}" ${i===2?'readonly':''}></label>
   <label class="rvField">模型名称<input type="text" id="rvModel" maxlength="101" autocomplete="off" spellcheck="false" value="${esc(draft[1])}"></label>
   <label class="rvField">凭据来源 · 仅示意<select id="rvKey">${option(i===1?['本机免密','会话凭据','环境变量']:['会话凭据','环境变量','系统凭据库'],draft[2]||0)}</select></label>
   <small>${i===1?'只将预设 Ollama 样例视为已验证离线。其他环回地址、代理或云别名均回退规则。':i===2?'官方预设限定地址。示例密钥不会出现在配置或迁移包中。':'外部仅支持 HTTPS，可填写基础路径或完整 Chat Completions 端点。更改地址会清除旧凭据。'}</small>
   ${i===1?btn('restoreOllama','恢复已核验样例'):''}`:'<div class="rvHint">无需账号或网络。对照同一技术的正反例，从 73 项技术卡查看练法与复测标准。</div>'}
   <div class="rvActions">${btn('saveModel','应用模拟配置','rvDark')}${btn('useRules','切回本机规则','',!s.active&&!i)}</div>
   <p id="rvFormState" role="status">${i!==s.active?'尚未应用，当前设置保持不变。':s.cause?'示例配置已应用。':'此页配置只在本次演示有效。'}</p>
  </div>
  <div class="rvStack">
   <div class="rvPane"><div class="rvRow"><h3>当前配置</h3><span class="rvChip ${reason?'rvAmber':''}">${reason?'已回退本机规则':external?'按次授权':'离线演示'}</span></div>
   <h3>${modelNames[s.active]}${s.active?' · '+esc(s.profiles[s.active][1]):''}</h3>
   <p>${s.active?esc(s.profiles[s.active][0]):'离线复盘 · 无外部请求'}</p>
   <div class="${reason?'rvCaution':'rvHint'}">${reason?reason+'。当前由本机规则回答。':external?'使用虚构摘要，核对接收地址、模型、计费提示后方可模拟外发。':s.active?'已验证离线 · 固定示例。真实环境仍需核实服务是否向下游转发。':'默认使用本机规则。'}</div>
   ${external&&!s.keys[s.active]?'<p>旧凭据已失效，仅可为新地址重新绑定示例凭据。</p>'+btn('bindKey','模拟绑定新凭据'):''}
   ${stage?`<div class="rvCaution">${stage==='authorized'?'单次授权待用 · 5 分钟有效，修改配置或重开隐私立即作废。':'模拟等待结果 · 授权已消耗，切换配置丢弃迟到响应。'}</div>
   <div class="rvActions">${stage==='authorized'?btn('dispatchNow','模拟发送','rvDark')+btn('expire','模拟授权过期'):btn('receive','接收示例结果','rvDark')+btn('badRef','模拟无效编号 E3')+btn('timeout','模拟超时')}${btn('abortRequest','取消本次请求')}</div>`:
   `<div class="rvActions">${btn('test',reason?'演示拦截与回退':external?'预览发送摘要':'试用示例摘要','rvDark')}${s.active&&!reason&&!external?btn('timeout','模拟超时')+btn('badRef','模拟无效编号 E3'):''}</div>`}
   <p id="rvTestResult" aria-live="polite">${esc(s.sent)}</p></div>
   <div class="rvPane"><h3>哪些数据会离开电脑？</h3><p>仅在逐次授权后，设计允许发送技术名称、场景、计数和最多 8 个匿名例子，附技术观察要点。</p><hr><p>视频、音频、姓名、路径、时间码、骨骼和原始笔记留在本机。超时、限流、错误证据或跳转均回退本机规则，不自动重试。</p></div>
   <div class="rvPane"><h3>视觉模型独立运行</h3><p>切换教练不改变原片、分析版本、比分和人工修订。</p>${link('localhub','查看重算与迁移')}</div>
  </div></div>
 </div>`+footer('L06 · M01','models','models'))
}
function result(origin,why){
 s.sent=why+'　对照 E1 和 E2，对手触球时，你是否已经离开后角？'
 by(origin==='memory'?'rvCoachText':'rvTestResult').textContent=s.sent
 toast(why)
}
function revoke(){
 const stage=request?.stage
 request=null
 s.sent=stage==='waiting'?'模拟请求已取消，迟到响应丢弃。':stage?'单次授权已作废。':''
}
function ask(origin){
 if(denial())return result(origin,denial()+' · 本机规则')
 if(!remote(s.active))return result(origin,role()+' · 模拟复盘')
 // Never let a previous receipt read as the outcome of an abandoned preview.
 s.sent=''
 by(origin==='memory'?'rvCoachText':'rvTestResult').textContent=''
 const training=origin==='memory'&&s.training
 modal('核对本次匿名摘要',`<p>${modelNames[s.active]} · ${esc(s.profiles[s.active][1])}<br>${esc(endpoint(s.active))}</p>
 <div class="rvHint">吊上网　/　${training?'训练达标':'实战观察'}<br>按下一拍过网对照，1 正例，1 负例。<br>E1　未过网 · 局面与原因待核<br>E2　已过网 · 局面与原因待核<br>观察点　对手触球时是否已开始回动。</div>
 <p>正式产品即使测试连接也可能计费。授权绑定本次内容、接收方与配置，5 分钟内仅可用一次。此处不联网、不计费。</p>
 ${origin==='models'?'<label><input type="checkbox" id="rvHoldConsent"> 分步演示过期、撤销或异常返回</label>':''}`,'send'+origin,'模拟单次授权')
}
function save(){
 const i=s.selected
 if(!i)return true
 const raw=by('rvURL').value.trim(),name=by('rvModel').value.trim()
 try{
  const url=new URL(raw)
  if(!/^https?:\/\//i.test(raw)||/[?#\\\s]/.test(raw)||url.username||url.password)throw Error('请填写不含密码、参数或片段的完整地址。')
  if(i===1&&!loopback(url))throw Error('Ollama 仅允许本机地址。')
  if(i===2&&raw!==profiles()[2][0])throw Error('官方预设不能更改地址。')
  if(!loopback(url)&&url.protocol!=='https:')throw Error('外部地址需要 HTTPS。')
  if(!/^[a-z0-9][a-z0-9_.:@/+-]{0,100}$/i.test(name))throw Error('请输入有效的模型名称。')
 }catch(e){by('rvFormState').textContent=e instanceof TypeError?'地址格式无效，请核对后重试。':e.message;return false}
 if(s.profiles[i][0]!==raw)s.keys[i]=false
 s.profiles[i]=[raw,name,+by('rvKey').value]
 return true
}
function modelAction(c){
 if(/^svc[0-3]$/.test(c)){
  if(request)revoke()
  s.selected=Number(c.at(-1));s.cause='';models();return
 }
 if(c==='sendmodels'||c==='sendmemory'){
  const origin=c.slice(4),hold=by('rvHoldConsent')?.checked
  close()
  if(denial()||!remote(s.active))return result(origin,'授权失效 · 回退本机规则')
  if(!hold)return result(origin,role()+' · 已模拟授权，未联网')
  request={stage:'authorized',until:Date.now()+300000,config:s.config}
  s.sent='';models();return
 }
 switch(c){
 case 'privacy':
  if(s.privacy)return modal('模拟关闭隐私模式','<p>关闭不触发请求，外部测试仍须逐次授权。重新开启后，未使用的授权失效，在途响应丢弃。</p>','disablePrivacy','模拟关闭')
  revoke();s.privacy=true;toast('已开启隐私，外发已阻止');break
 case 'disablePrivacy':close();revoke();s.privacy=false;break
 case 'saveModel':
  if(!save())return
  revoke();s.config++;s.active=s.selected;s.cause='apply'
  toast(denial()||'模拟配置已应用');break
 case 'bindKey':revoke();s.keys[s.active]=true;s.config++;toast('已模拟重新绑定，仅适用于当前地址');break
 case 'restoreOllama':by('rvURL').value=profiles()[1][0];by('rvModel').value=profiles()[1][1];by('rvFormState').textContent='已填入固定样例，点击应用后生效。';return
 case 'useRules':revoke();s.active=s.selected=0;s.config++;toast('已切回本机规则');break
 case 'test':return ask('models')
 case 'expire':case 'dispatchNow':
  if(request?.stage!=='authorized')return
  if(c==='expire'||Date.now()>=request.until||request.config!==s.config||denial()){
   revoke();s.sent='授权过期或失效，请重新预览。'
  }else request.stage='waiting'
  break
 case 'abortRequest':revoke();break
 case 'receive':case 'timeout':case 'badRef':{
  if(remote(s.active)&&(request?.stage!=='waiting'||request.config!==s.config||denial()))return
  request=null;models()
  const why=c==='receive'?role()+' · 已模拟授权，未联网':c==='badRef'?'E3 未在本次证据中 · 已丢弃，回退本机规则':'模拟超时 · 不重试，回退本机规则'
  return result('models',why)
 }
 default:return false
 }
 models()
}
