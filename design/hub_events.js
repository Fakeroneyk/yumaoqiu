function render(){hub();memory();models()}
function restoreFocus(el){
 if(!el||popup.open)return
 const area=el.closest('section')||document.querySelector('section.rvArea.vShow')
 const target=el.isConnected&&!el.disabled?el:area?.querySelector('[data-rv="'+el.dataset.rv+'"]:not(:disabled)')
 const fallback=area?.querySelector('[data-rv]:not(:disabled)')
 ;(target||fallback)?.focus({preventScroll:true})
}
popup.addEventListener('cancel',e=>{e.preventDefault();close()})
popup.addEventListener('click',e=>{
 if(e.target!==popup)return
 const r=popup.getBoundingClientRect()
 if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close()
})
document.addEventListener('click',e=>{
 const el=e.target.closest('[data-rv]');if(!el||el.disabled)return
 const origin=popup.contains(el)?lastFocus:el
 const c=el.dataset.rv
 if(c==='dismiss'){close();return}
 if(c==='reset')return modal('重置三页演示？','<p>将清空本机管理、个人技术记忆、模型与隐私的模拟变更和授权。不影响录像工作台、真实标记或成长档案。</p>','confirmReset','重置示例')
 if(c==='confirmReset'){close();request=null;s=state();render();toast('三页演示已重置')}
 else if(localAction(c)===false&&recall(c)===false)modelAction(c)
 if(['plan','third','seen0','seen1'].includes(c))s.revision++
 restoreFocus(origin)
})
by('localhub').addEventListener('change',e=>{
 if(e.target.id==='rvDays'){
  s.days=+e.target.value;hub();by('rvDays').focus({preventScroll:true});toast('模拟清理设置已更新')
 }
})
by('memory').addEventListener('change',e=>{
 if(e.target.id==='rvActor'){
  s.actor=+e.target.value;s.sent='';s.plan=s.plans[s.actor];s.extra=s.repeat[2*s.actor+Number(s.training)];s.pick=0
  memory();by('rvActor').focus({preventScroll:true})
 }
})
by('models').addEventListener('input',e=>{
 if(request){
  revoke()
  by('rvTestResult').textContent=s.sent
  const actions=by('rvTestResult').previousElementSibling
  actions.previousElementSibling.textContent='更改设置使原授权失效。请应用新配置。'
  actions.replaceChildren()
 }
 by('rvFormState').textContent=e.target.id==='rvURL'?'新地址需另行核验，应用后原地址的凭据失效。':'修改尚未应用。'
})
window.addEventListener('rallypage',e=>{
 if(popup.open)close()
 if(request)revoke()
 if(e.detail==='memory')memory()
 if(e.detail==='models')models()
 if(e.detail==='localhub')hub()
})
render()
