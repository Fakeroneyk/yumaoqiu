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
    if(!options.length || (options.length>1 &&
       options[1].distance-options[0].distance<options[0].player.size*.32)) return null
    return options[0].player
  }
  // A single missing observation blanks the readings immediately. Only allow
  // a short recovery in the same small region, never interpolate an action.
  function recover(players,anchor,aspect,elapsed) {
    if(elapsed<=0 || elapsed>220) return null
    const options=nearby(players,anchor,aspect)
    if(options.length!==1) return null
    const {player,distance}=options[0]
    if(distance>.6*anchor.size || Math.abs(player.size-anchor.size)>.23*anchor.size) return null
    return player
  }
  const expired=(probe,t)=>Boolean(probe && (t<probe.ms || t-probe.ms>220))
  globalThis.RallyFocus=Object.freeze({visible,describe,match,nearby,recover,expired})
})()
