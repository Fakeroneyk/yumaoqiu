// TEST-313. The caller selects the player and resets on a seek or a new lock.
// All distances and joint angles are projections in the original video plane.
;(() => {
  'use strict'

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
  function angle(a,b,c,scale) {
    if (!b || !c) return null
    const u = distance(a,b), v = distance(b,c)
    if (Math.min(u,v) < Math.max(6,.14*scale) || Math.max(u,v) > 1.6*scale) return null
    const x = a.x-b.x, y = a.y-b.y, dx = c.x-b.x, dy = c.y-b.y
    return Math.round(Math.atan2(Math.abs(x*dy-y*dx),x*dx+y*dy)*180/Math.PI)
  }

  function sample(pose,t,w,h,side) {
    const hand = side === 'left' ? 0 : 1
    const at = i => point(pose,i+hand,w,h)
    const shoulder = at(11), hip = at(23)
    if (!shoulder || !hip) return null
    const scale = distance(shoulder,hip)
    if (scale < 24) return null
    const wrist = at(15), ankle = at(27), other = point(pose,28-hand,w,h)
    const elbow = angle(shoulder,at(13),wrist,scale)
    const knee = angle(hip,at(25),ankle,scale)
    const spread = ankle && other && Math.max(distance(ankle,hip),distance(other,hip)) <= 3*scale
      ? Math.abs(ankle.x-other.x) : null
    return {t,w,h,side,hip,scale,elbow,knee,spread,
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
          return {...range('肘',a.elbow,p.elbow),title:'挥动线索',note:name+'腕原在肩上方，相对肩移动 '+Math.round(Math.hypot(dx,dy))+
            ' 像素。慢放看肘角变化和手臂收回的先后。'}
        }
        if (a.up <= 0 && p.up >= .2*scale && dy >= .45*scale && supported(b => (b.up-a.up)/dy)) {
          return {...range('肘',a.elbow,p.elbow),title:'举拍线索',note:name+'腕从肩部或更低处抬到肩上方 '+Math.round(p.up)+
            ' 像素。慢放看肘和手腕谁先上移。'}
        }
      }
      if (leg && p.spread >= scale && p.spread-a.spread >= .4*scale && a.knee-p.knee >= 15 &&
          supported(b => (b.spread-a.spread)/(p.spread-a.spread))) {
        return {...range('膝',a.knee,p.knee),title:'跨步线索',note:'双踝横距从 '+Math.round(a.spread)+' 增至 '+Math.round(p.spread)+
          ' 像素，'+name+'膝投影角从 '+a.knee+'° 变为 '+p.knee+'°。接着看双脚何时收回。'}
      }
    }
    return null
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
    function push(pose,ms,width,height,side) {
      if (side !== 'left' && side !== 'right') return unavailable('请先选择球员的持拍手。')
      if (!Array.isArray(pose) || !Number.isFinite(ms) || ms < 0 ||
          !Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width < 1 || height < 1) {
        return unavailable('等待选中球员的清晰画面。')
      }
      const p = sample(pose,Math.round(ms),width,height,side)
      if (!p) return unavailable('请确认持拍侧的肩和髋清晰入镜。')
      const name = side === 'left' ? '左' : '右'
      const metrics = []
      if (p.elbow !== null) metrics.push({label:name+'肘投影角',value:p.elbow+'°'})
      if (p.knee !== null) metrics.push({label:name+'膝投影角',value:p.knee+'°'})
      if (p.spread !== null) metrics.push({label:'双踝横距',value:Math.round(p.spread)+' 像素'})
      if (!metrics.length) return unavailable('请让持拍臂或双腿完整入镜。')

      // Only the selected player's reliable body joints. Never retain an
      // image, face landmarks or references to mutable detector results.
      const joints=Array(33).fill(null)
      for(let i=11;i<33;i++) {
        if(!point(pose,i,width,height)) continue
        const {x,y,visibility}=pose[i]
        joints[i]={x,y,visibility}
      }
      p.record={t:p.t,pose:joints,metrics:metrics.map(m=>({...m}))}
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
      if (motion) return {metrics,phase:motion.title,note:motion.note,event}
      const high = p.elbow !== null && p.up >= .2*p.scale
      const note = p.elbow === null ? '持拍臂看不清，暂不判断挥动。'
        : high ? name+'腕在肩上方 '+Math.round(p.up)+' 像素。接着看前臂如何展开。'
        : '按原画面投影测量。对照相似动作，看抬手和迈步的先后。'
      return {metrics,phase:high ? '手腕高于肩' : '动作观察',note,event}
    }
    return {reset,push}
  }

  globalThis.RallyForm = Object.freeze({create})
})()
