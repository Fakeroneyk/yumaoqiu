// TEST-313. The caller selects the player and resets on a seek or a new lock.
// All distances and joint angles are projections in the original video plane.
;(() => {
  'use strict'

  // Reflecting normalised landmarks can put the same half degree or
  // half pixel just below the tie. Never use this tolerance for time.
  const projectionEpsilon=1e-9
  function rounded(value) {
    const half=Math.floor(value)+.5
    return Math.round(Math.abs(value-half)<=projectionEpsilon?half:value)
  }
  const distance = (a,b) => Math.hypot(a.x-b.x,a.y-b.y)
  const reliable = p => Number.isFinite(p) && p >= .65 && p <= 1
  function point(pose,i,w,h) {
    const p = pose[i]
    if (!p || !reliable(p.visibility) || (p.presence !== undefined && !reliable(p.presence)) ||
        !Number.isFinite(p.x) || !Number.isFinite(p.y) ||
        p.x < 0 || p.x > 1 || p.y < 0 || p.y > 1) return null
    return {x:p.x*w,y:p.y*h}
  }

  // Angle ABC, straight = 180 degrees. A very short projected bone makes
  // this angle sensitive to a few pixels of landmark error.
  function tooShort(length,scale) {
    return length<Math.max(6,.14*scale)-projectionEpsilon
  }
  function angle(a,b,c,scale) {
    if (!b || !c) return null
    const u = distance(a,b), v = distance(b,c)
    if (tooShort(Math.min(u,v),scale) || Math.max(u,v)>1.6*scale+projectionEpsilon) return null
    const x = a.x-b.x, y = a.y-b.y, dx = c.x-b.x, dy = c.y-b.y
    return rounded(Math.atan2(Math.abs(x*dy-y*dx),x*dx+y*dy)*180/Math.PI)
  }

  function sample(pose,t,w,h,side) {
    const hand = side === 'left' ? 0 : 1
    const name=hand?'右':'左'
    const at = i => point(pose,i+hand,w,h)
    const shoulder = at(11), hip = at(23)
    if (!shoulder || !hip) return {reason:name+(!shoulder?'肩':'髋')+'看不清，试试前后微调 0.1 秒再选。'}
    const scale = distance(shoulder,hip)
    if (scale < 24-projectionEpsilon) return {reason:'肩到髋在画面里太小，换到球员离镜头更近的时刻再选。'}
    const wrist = at(15), ankle = at(27), other = point(pose,28-hand,w,h)
    const arm=at(13),leg=at(25)
    const elbow = angle(shoulder,arm,wrist,scale)
    const knee = angle(hip,leg,ankle,scale)
    const spread = ankle && other && Math.max(distance(ankle,hip),distance(other,hip)) <= 3*scale+projectionEpsilon
      ? Math.abs(ankle.x-other.x) : null
    const gaps=[]
    const explain=(a,b,c,joint,end,limb)=>{
      if(!b || !c) return name+(!b?joint:end)+'看不清'
      return name+limb+'投影'+(tooShort(Math.min(distance(a,b),distance(b,c)),scale)?'太短':'长度异常')
    }
    if(elbow===null) gaps.push(explain(shoulder,arm,wrist,'肘','腕','臂'))
    if(knee===null) gaps.push(explain(hip,leg,ankle,'膝','踝','腿'))
    if(spread===null && ankle) gaps.push(!other?(hand?'左':'右')+'踝看不清':'双踝位置不稳定')
    const hint=gaps.length?gaps.join('，')+'。':''
    return {t,w,h,side,hip,scale,elbow,knee,spread,hint,
      x:wrist ? wrist.x-shoulder.x : null, up:wrist ? shoulder.y-wrist.y : null}
  }

  // Require progress on an intermediate observation. A single displaced
  // landmark or a stationary pose is not enough to mark a movement.
  function movement(history,p,name) {
    let arm = p.elbow !== null, leg = p.knee !== null && p.spread !== null
    for (let i=history.length-1; i>=0; i--) {
      const a = history[i]
      arm = arm && a.elbow !== null
      leg = leg && a.knee !== null && a.spread !== null
      if (!arm && !leg) break
      if (p.t-a.t < 100 || i === history.length-1) continue
      const scale = (p.scale+a.scale)/2
      if (Math.abs(p.scale-a.scale) > .22*scale) break
      const range=(joint,before,after)=>({from:a.t,summary:name+joint+' '+before+'° → '+after+'°'})
      const supported = progress => {
        for (let j=i+1; j<history.length; j++) {
          const b = history[j]
          if (b.t-a.t < 30 || p.t-b.t < 30) continue
          const fraction = progress(b)
          if (fraction >= .2 && fraction <= .85) return true
        }
        return false
      }
      if (arm) {
        const dx = p.x-a.x, dy = p.up-a.up
        if (a.up >= .2*scale && (dy <= -.65*scale || Math.abs(dx) >= .8*scale) &&
            supported(b => ((b.x-a.x)*dx+(b.up-a.up)*dy)/(dx*dx+dy*dy))) {
          return {...range('肘',a.elbow,p.elbow),title:'挥动线索',note:name+'腕原在肩上方，相对肩移动 '+rounded(Math.hypot(dx,dy))+
            ' 像素。慢放看肘角变化和手臂收回的先后。'}
        }
        if (a.up <= 0 && p.up >= .2*scale && dy >= .45*scale && supported(b => (b.up-a.up)/dy)) {
          return {...range('肘',a.elbow,p.elbow),title:'举拍线索',note:name+'腕从肩部或更低处抬到肩上方 '+rounded(p.up)+
            ' 像素。慢放看肘和手腕谁先上移。'}
        }
      }
      if (leg && p.spread >= scale && p.spread-a.spread >= .4*scale && a.knee-p.knee >= 15 &&
          supported(b => (b.spread-a.spread)/(p.spread-a.spread))) {
        return {...range('膝',a.knee,p.knee),title:'跨步线索',note:'双踝横距从 '+rounded(a.spread)+' 增至 '+rounded(p.spread)+
          ' 像素，'+name+'膝投影角从 '+a.knee+'° 变为 '+p.knee+'°。接着看双脚何时收回。'}
      }
    }
    return null
  }

  // Recheck the saved pose using the same projection as the original
  // reading. Never derive a number from a label or silently fill a blank.
  function observation(record,side,step) {
    if(!Array.isArray(record?.pose) || !Array.isArray(record.metrics) ||
        !Number.isSafeInteger(record.width) || record.width<1 ||
        !Number.isSafeInteger(record.height) || record.height<1) return null
    const p=sample(record.pose,record.t,record.width,record.height,side)
    if(p.reason) return null
    const value=step?p.knee:p.elbow
    const field=step?'膝投影角':'肘投影角'
    const name=(side==='left'?'左':'右')+field
    const readings=record.metrics.filter(m=>typeof m?.label==='string' && m.label.endsWith(field))
    if(value===null || readings.length!==1 || readings[0].label!==name ||
        readings[0].value!==value+'°') return null
    return {value,name,p}
  }
  function hasSpread({p},record) {
    const entries=record.metrics.filter(m=>m?.label==='双踝横距')
    return p.spread!==null && entries.length===1 && entries[0].value===rounded(p.spread)+' 像素'
  }
  function wristLevel({p}) {
    // Avoid switching above/below for a near-level wrist. This is a
    // display band in the image plane, not a technique threshold.
    const band=Math.max(2,.05*p.scale)
    if(Math.abs(p.up)<=band+projectionEpsilon) return '附近'
    return p.up>0?'上方':'下方'
  }
  function guideFor(a,A,B,left,right) {
    if(a.title==='跨步线索') {
      if(!hasSpread(A,left) || !hasSpread(B,right)) return '双踝横距读数不足，换到双脚都看得清的时刻。'
      return '从跨步起点看，双踝横距增大时，持拍侧膝角是否也在变小？'
    }
    const side=a.side==='left'?'左':'右'
    const x=wristLevel(A),y=wristLevel(B)
    const levels=x===y?'两侧'+side+'腕都在'+side+'肩'+x+'。':
      'A 的'+side+'腕在'+side+'肩'+x+'，B 在'+side+'肩'+y+'。'
    return levels+(a.title==='举拍线索'?'从举拍起点看，手腕何时抬到肩的高度？':
      '回看挥动前后，手腕移动时肘角怎样变化？')
  }
  function contrast(a,b,left,right) {
    const different=a.title!==b.title,opposite=a.side!==b.side
    if(different || opposite) {
      const reasons=[different?'动作类型不同':'',opposite?'持拍手不同':''].filter(Boolean)
      return {difference:reasons.join('、')+'，请分别看两侧读数。',
        guide:'建议选同一持拍手、相似来球下的同类动作。'}
    }
    if(!['举拍线索','挥动线索','跨步线索'].includes(a.title) || !['left','right'].includes(a.side))
      return {difference:'无法确认动作类型或持拍手。',guide:'请换一组动作。'}
    const step=a.title==='跨步线索'
    const A=observation(left,a.side,step),B=observation(right,b.side,step)
    if(!A || !B) {
      const missing=!A && !B?'A、B':A?'B':'A'
      return {difference:missing+' 的'+(step?'膝':'肘')+'角读数不足，无法比较。',
        guide:'换到两侧关节都清楚的时刻再看。'}
    }
    const delta=B.value-A.value
    const difference=delta===0?'A、B 的'+A.name+'都显示为 '+A.value+'°。':
      'A 的'+A.name+'为 '+A.value+'°，B 为 '+B.value+'°，B 比 A '+(delta>0?'大':'小')+' '+Math.abs(delta)+'°。'
    return {difference,guide:guideFor(a,A,B,left,right)}
  }

  function create() {
    const history = []
    const emitted = new Map()
    function reset() {
      history.length = 0
      emitted.clear()
    }
    function unavailable(note) {
      reset()
      return {metrics:[],phase:'暂停观察',note,event:null}
    }
    function push(pose,ms,width,height,side,pts=null) {
      if (side !== 'left' && side !== 'right') return unavailable('请先选择球员的持拍手。')
      if (!Array.isArray(pose) || !Number.isFinite(ms) || ms < 0 ||
          !Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width < 1 || height < 1) {
        return unavailable('等待选中球员的清晰画面。')
      }
      const p = sample(pose,Math.round(ms),width,height,side)
      if (p.reason) return unavailable(p.reason)
      const name = side === 'left' ? '左' : '右'
      const metrics = []
      if (p.elbow !== null) metrics.push({label:name+'肘投影角',value:p.elbow+'°'})
      if (p.knee !== null) metrics.push({label:name+'膝投影角',value:p.knee+'°'})
      if (p.spread !== null) metrics.push({label:'双踝横距',value:rounded(p.spread)+' 像素'})
      if (!metrics.length) return unavailable(p.hint+'试试前后微调 0.1 秒再选。')

      // Only the selected player's reliable body joints. Never retain an
      // image, face landmarks or references to mutable detector results.
      const joints=Array(33).fill(null)
      for(let i=11;i<33;i++) {
        if(!point(pose,i,width,height)) continue
        const {x,y,visibility}=pose[i]
        joints[i]={x,y,visibility}
      }
      p.record={t:p.t,pts,width,height,pose:joints,metrics:metrics.map(m=>({...m}))}
      const last = history.at(-1)
      if (last && (p.t < last.t || p.t-last.t > 350 || p.w !== last.w || p.h !== last.h ||
          p.side !== last.side || distance(last.hip,p.hip) > 1.25*p.scale ||
          Math.abs(last.scale-p.scale) > .3*last.scale)) reset()
      while (history.length && (p.t-history[0].t > 650 || history.length >= 64)) history.shift()
      const fresh = history.at(-1)?.t !== p.t
      const motion = fresh && movement(history,p,name)
      if (fresh) history.push(p)
      else history[history.length-1] = p
      let event = null
      if (motion && p.t-(emitted.get(motion.title) ?? -Infinity) >= 800) {
        emitted.set(motion.title,p.t)
        event = {t:p.t,side,...motion,samples:history.filter(s=>s.t>=motion.from).map(s=>s.record)}
      }
      if (motion) return {metrics,phase:motion.title,note:motion.note,hint:p.hint,event}
      const high = p.elbow !== null && p.up >= .2*p.scale
      const note = p.elbow === null ? '持拍臂看不清，暂不判断挥动。'
        : high ? name+'腕在肩上方 '+rounded(p.up)+' 像素。接着看前臂如何展开。'
        : '按原画面投影测量。对照相似动作，看抬手和迈步的先后。'
      return {metrics,record:p.record,phase:high ? '手腕高于肩' : '动作观察',note,hint:p.hint,event}
    }
    return {reset,push}
  }

  globalThis.RallyForm = Object.freeze({create,contrast})
})()
