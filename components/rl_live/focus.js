// Distances are expressed in video heights so that a wide frame does not widen a lock.
;(() => {
  'use strict'
  const visible = p => !!p && p.x>=0 && p.x<=1 && p.y>=0 && p.y<=1 &&
    p.visibility>=.5 && (p.presence===undefined || p.presence>=.5)
  function describe(poses,aspect) {
    const found=[]
    const distance=(a,b)=>Math.hypot((a.x-b.x)*aspect,a.y-b.y)
    for(const pose of poses) {
      const core=[11,12,23,24].map(i=>pose[i])
      if(!core.every(visible)) continue
      const [a,b,c,d]=core
      const size=(distance(a,c)+distance(b,d))/2
      if(size<.023 || size>.66) continue
      const player={pose,size,x:(a.x+b.x+c.x+d.x)/4,y:(a.y+b.y+c.y+d.y)/4}
      if(found.some(q=>{
        const scale=Math.min(q.size,size)
        return Math.abs(q.size-size)<.2*scale &&
          [11,12,23,24].every(i=>distance(q.pose[i],pose[i])<.24*scale)
      })) continue
      found.push(player)
    }
    return found
  }
  // Merge observations from the same frame only. Keep one coherent skeleton,
  // never splice joints from two people or count a zoomed player twice.
  function merge(wide,zoom,aspect) {
    if(!zoom.length) return wide
    const links=new Map([...wide,...zoom].map(p=>[p,[]]))
    const distance=(a,b)=>Math.hypot((a.x-b.x)*aspect,a.y-b.y)
    const quality=p=>[13,14,15,16,25,26,27,28].reduce((n,i)=>n+Number(visible(p.pose[i])),0)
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
        people.push(quality(b)>=quality(a)?b:a)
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
  function match(players,point,aspect) {
    const options=nearby(players,point,aspect)
    if(!options.length || options[0].player.conflict || (options.length>1 &&
       options[1].distance-options[0].distance<options[0].player.size*.32)) return null
    return options[0].player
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
  globalThis.RallyFocus=Object.freeze({visible,describe,merge,match,nearby,recover,expired})
})()
