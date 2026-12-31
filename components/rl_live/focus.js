// Distances are expressed in video heights so that a wide frame does not widen a lock.
;(() => {
  'use strict'
  const visible = p => !!p && p.x>=0 && p.x<=1 && p.y>=0 && p.y<=1 &&
    p.visibility>=.5 && (p.presence===undefined || p.presence>=.5)
  const limbs=[13,14,15,16,25,26,27,28]
  // Similar torsos alone cannot establish that the same action was seen.
  // Compare the limb relative to its own shoulder or hip in source pixels.
  function disagree(a,b,aspect) {
    return limbs.some(i=>{
      const u=a.pose[i], v=b.pose[i]
      if(!visible(u) || !visible(v)) return false
      const origin=(i<25?11:23)+(i%2===0?1:0)
      const p=a.pose[origin], q=b.pose[origin]
      return Math.hypot((u.x-p.x-v.x+q.x)*aspect,u.y-p.y-v.y+q.y)>.6*Math.min(a.size,b.size)
    })
  }
  function describe(poses,aspect) {
    const found=[]
    const groups=new Map()
    const distance=(a,b)=>Math.hypot((a.x-b.x)*aspect,a.y-b.y)
    for(const pose of poses) {
      const core=[11,12,23,24].map(i=>pose[i])
      if(!core.every(visible)) continue
      const [a,b,c,d]=core
      const size=(distance(a,c)+distance(b,d))/2
      if(size<.023 || size>.66) continue
      const player={pose,size,x:(a.x+b.x+c.x+d.x)/4,y:(a.y+b.y+c.y+d.y)/4}
      const duplicate=found.find(q=>{
        const scale=Math.min(q.size,size)
        return Math.abs(q.size-size)<.2*scale &&
          [11,12,23,24].every(i=>distance(q.pose[i],pose[i])<.24*scale)
      })
      if(duplicate) {
        duplicate.multiple=true
        // Duplicate candidates within one detector pass cannot be
        // disambiguated by taking whichever skeleton arrived first.
        duplicate.duplicate=true
        const group=groups.get(duplicate)
        if(group.some(q=>disagree(q,player,aspect))) duplicate.conflict=true
        group.push(player)
      } else {
        found.push(player)
        groups.set(player,[player])
      }
    }
    return found
  }
  // Merge observations from the same frame only. Keep one coherent skeleton,
  // never splice joints from two people or count a zoomed player twice.
  function merge(wide,zoom,aspect) {
    if(!zoom.length) return wide
    const links=new Map([...wide,...zoom].map(p=>[p,[]]))
    const distance=(a,b)=>Math.hypot((a.x-b.x)*aspect,a.y-b.y)
    const quality=p=>limbs.reduce((n,i)=>n+Number(visible(p.pose[i])),0)
    for(const p of zoom) for(const q of wide) {
      const size=Math.min(p.size,q.size)
      if(distance(p,q)>.28*size || Math.abs(p.size-q.size)>.3*size) continue
      if([11,12,23,24].every(i=>distance(p.pose[i],q.pose[i])<.42*size)) {
        links.get(p).push(q)
        links.get(q).push(p)
      }
    }
    const people=[]
    for(const start of links.keys()) {
      const group=new Set([start])
      for(const node of group) {
        for(const other of links.get(node)) group.add(other)
        links.delete(node)
      }
      if(group.size===1) people.push(start)
      else if(group.size===2) {
        const [a,b]=group
        const better=quality(b)>=quality(a)?b:a
        // Do not refine this representative again. It may lack a joint
        // seen only in the other source observation.
        people.push(a.conflict || b.conflict || disagree(a,b,aspect)
          ? {...better,conflict:true} : {...better,multiple:true,duplicate:!!(a.duplicate || b.duplicate)})
      } else {
        // Never collapse several observations onto the same person. Keep the
        // view separating the most candidates, but do not infer a selection.
        const a=wide.filter(p=>group.has(p)),b=zoom.filter(p=>group.has(p))
        for(const p of b.length>a.length?b:a) people.push({...p,conflict:true})
      }
    }
    return people
  }
  function nearby(players,point,aspect) {
    const options=[]
    for(const player of players) {
      const {x,y,size}=player
      const dx=(x-point.x)*aspect, dy=y-point.y
      const distance=Math.hypot(dx,dy)
      if(point.size) {
        if(Math.abs(size-point.size)>.37*point.size ||
          distance>Math.min(.13,.82*point.size)) continue
      } else if(Math.hypot(dx,dy*.6)>Math.max(.035,size*.85)) continue
      options.push({player,distance})
    }
    options.sort((a,b)=>a.distance-b.distance)
    return options
  }
  // A lone observation may also be within reach of another previous player.
  // Use that player's size to apply the same forward gate as normal tracking.
  function contested(candidate,others,aspect,anchor,players) {
    if(!others.some(other=>nearby([candidate],other,aspect).length)) return false
    // Two visible players can have different, clearly closer destinations.
    // Never apply this exception through a gap or with a third possible owner.
    if(!anchor || others.length!==1 || players.length!==2) return true
    const other=others[0]
    const primary=nearby(players,anchor,aspect)
    const second=nearby(players,other,aspect)
    // Mirrored normalized coordinates can round to opposite sides of equality.
    const epsilon=1e-10
    if(primary.length!==1 || primary[0].player!==candidate || primary[0].distance>.32*anchor.size+epsilon ||
        second.length!==2 || second[0].player===candidate || second[0].player.conflict) return true
    return second[0].distance>.32*other.size+epsilon ||
      second[1].distance-second[0].distance<.32*other.size-epsilon
  }
  function match(players,point,aspect) {
    const options=nearby(players,point,aspect)
    if(!options.length || options[0].player.conflict || (options.length>1 &&
       options[1].distance-options[0].distance<options[0].player.size*.32)) return null
    return options[0].player
  }
  // A manual selection is narrower than a person's possible travel between
  // frames. In particular, never use a fixed minimum radius for a distant tap.
  function pick(players,request,aspect) {
    const b=request.box
    const inside=p=>p.x>=b.x && p.x<=b.x+b.w && p.y>=b.y && p.y<=b.y+b.h
    const candidates=b ? players.filter(inside) : players.filter(p=>
      Math.hypot((p.x-request.x)*aspect,(p.y-request.y)*.72)<=.65*p.size)
    const p=candidates[0]
    if(candidates.length>1 || p?.conflict) return {player:null,ambiguous:true}
    if(!p) return {player:null,ambiguous:false}
    if(b && (p.size<.15*b.h || p.size>.46*b.h ||
        ![11,12,23,24].every(i=>inside(p.pose[i])))) return {player:null,ambiguous:false}
    return {player:p,ambiguous:false}
  }
  function regions({x,y,box},aspect) {
    const sizes=box ? [Math.max(box.h,box.w*aspect)*1.22,box.h*1.82,box.h*1.03] : [.66,.35,.21]
    const result=[]
    for(const extent of sizes) {
      const h=Math.min(1,Math.max(.12,extent))
      const w=Math.min(1,h/aspect)
      if(result.some(r=>Math.abs(r.h-h)<.01)) continue
      result.push({x:Math.max(0,Math.min(1-w,x-w/2)),
        y:Math.max(0,Math.min(1-h,y-h/2)),w,h})
    }
    return result
  }
  // One additional view on a still image. Leave space below the torso for
  // the feet, and measure the returned joints in source coordinates only.
  function detailRegion({x,y,size},aspect) {
    const h=Math.min(1,Math.max(.12,size*5.5)), w=Math.min(1,h/aspect)
    return {x:Math.max(0,Math.min(1-w,x-w/2)),y:Math.max(0,Math.min(1-h,y+size*.4-h/2)),w,h}
  }
  function refinement(people,anchor,zoom,aspect,request) {
    if(!anchor || anchor.conflict || anchor.multiple || !people.includes(anchor)) return null
    const options=nearby(zoom,anchor,aspect)
    if(options.length!==1) return null
    const p=options[0].player
    if(p.conflict || p.multiple || nearby(people,anchor,aspect).length!==1 ||
        nearby(people,p,aspect).length!==1 || pick(zoom,p,aspect).player!==p ||
        pick(people,p,aspect).player!==anchor) return null
    if(contested(p,people.filter(q=>q!==anchor),aspect)) return null
    if(request && pick(zoom,request,aspect).player!==p) return null
    // Reuse the same four-point fit and limb disagreement checks as the
    // full-frame merger, but always take the candidate as one intact pose.
    const pair=merge([anchor],[p],aspect)
    return pair.length===1 && !pair[0].conflict?p:null
  }
  // A single missing observation blanks the readings immediately. Only allow
  // a short recovery in the same small region, never interpolate an action.
  function recover(players,anchor,aspect,elapsed) {
    if(elapsed<=0 || elapsed>220) return null
    const options=nearby(players,anchor,aspect)
    if(options.length!==1 || options[0].player.conflict) return null
    const {player,distance}=options[0]
    if(distance>.6*anchor.size || Math.abs(player.size-anchor.size)>.23*anchor.size) return null
    return player
  }
  const expired=(probe,t)=>Boolean(probe && (t<probe.ms || t-probe.ms>220))
  globalThis.RallyFocus=Object.freeze({visible,describe,merge,match,pick,regions,nearby,contested,recover,expired,
    detailRegion,refinement})
})()
