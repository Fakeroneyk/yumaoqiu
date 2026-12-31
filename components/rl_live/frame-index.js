// Offline MP4 display order for step controls. The player remains the
// decoder. No payload scan, guessed rate or extrapolated final frame.
;(() => {
  'use strict'
  const maxBytes=32*1024*1024,maxFrames=2_000_000,maxBoxes=4096
  function check(ok) {
    if(!ok) throw Error('unavailable frame index')
  }
  function integer(n) {
    check(Number.isSafeInteger(n))
    return n
  }
  function wide(view,p,signed=false) {
    return integer((signed?view.getInt32(p):view.getUint32(p))*4294967296+view.getUint32(p+4))
  }
  function header(view,remaining) {
    const type=String.fromCharCode(...new Uint8Array(view.buffer,view.byteOffset+4,4))
    const size=view.getUint32(0),head=size===1?16:8
    const length=size===1?wide(view,8):size||remaining
    check(length>=head && length<=remaining)
    return {type,head,length}
  }
  function children(view) {
    const entries=new Map()
    let n=0
    for(let p=0;p<view.byteLength;) {
      check(++n<=maxBoxes)
      const left=view.byteLength-p,offset=view.byteOffset+p
      const {type,head,length}=header(new DataView(view.buffer,offset,left),left)
      const group=entries.get(type)||[]
      group.push(new DataView(view.buffer,offset+head,length-head))
      entries.set(type,group)
      p+=length
    }
    return {
      all:key=>entries.get(key)||[],
      get(key,optional=false) {
        const group=entries.get(key)
        if(!group && optional) return null
        check(group?.length===1)
        return group[0]
      }
    }
  }
  function version(box,maximum=0) {
    const v=box.getUint8(0)
    check(v<=maximum && box.getUint32(0)===v*16777216)
    return v
  }
  function timing(box) {
    const v=version(box,1)
    const rate=box.getUint32(v?20:12),duration=v?wide(box,24):box.getUint32(16)
    check(rate>0 && duration>0 && (v || duration!==0xffffffff))
    return {rate,duration}
  }
  function rows(box,start,width,limit) {
    const n=box.getUint32(start-4)
    check(n>0 && n<=limit && start+width*n===box.byteLength)
    return n
  }
  // Only an optional leading empty edit and one normal-speed media
  // segment can be mapped unambiguously by this viewer.
  function edits(track) {
    const edts=track.get('edts',true)
    if(!edts) return {gap:0,trim:0}
    const list=children(edts).get('elst'),v=version(list,1),width=v?20:12
    const n=rows(list,8,width,2)
    let gap=0
    for(let i=0;i<n;i++) {
      const p=8+i*width
      const duration=v?wide(list,p):list.getUint32(p)
      const trim=v?wide(list,p+8,true):list.getInt32(p+4)
      check(duration>0 && list.getUint32(p+width-4)===65536)
      if(i===n-1) {
        check(trim>=0)
        return {gap,trim,duration}
      }
      check(trim===-1)
      gap=duration
    }
  }
  function samples(table,ranges) {
    const sizes=table.get('stsz'),fixed=sizes.getUint32(4)
    version(sizes)
    const count=rows(sizes,12,fixed?0:4,maxFrames)
    const layout=table.get('stsc'),small=table.get('stco',true),large=table.get('co64',true)
    check(!table.get('stz2',true) && !!small!==!!large)
    const chunks=small||large,width=small?4:8
    version(layout)
    version(chunks)
    const n=rows(chunks,8,width,count),groups=rows(layout,8,12,n)
    const descriptions=table.get('stsd')
    version(descriptions)
    check(descriptions.getUint32(4)===1 && descriptions.getUint32(8)===descriptions.byteLength-8 &&
      descriptions.byteLength>=24)
    let sample=0,index=0,per=0,group=0,next=layout.getUint32(8),end=0,range=0
    check(next===1)
    for(let k=1;k<=n;k++) {
      if(next===k) {
        const p=8+12*group
        per=layout.getUint32(p+4)
        check(layout.getUint32(p+8)===1 && per>0)
        if(++group<groups) {
          next=layout.getUint32(p+12)
          check(next>k && next<=n)
        }
      }
      check(sample+per<=count)
      const start=small?chunks.getUint32(8+index):wide(chunks,8+index)
      index+=width
      check(start>=end)
      end=start
      for(let j=0;j<per;j++) {
        const size=fixed||sizes.getUint32(12+4*sample)
        check(size>0)
        end=integer(end+size)
        sample++
      }
      while(range<ranges.length && start>=ranges[range][1]) range++
      check(range<ranges.length && start>=ranges[range][0] && end<=ranges[range][1])
    }
    check(sample===count)
    return count
  }
  function expand(box,count,composition,visit) {
    const signed=version(box,composition?1:0)
    const n=rows(box,8,8,count)
    let i=0
    for(let r=0;r<n;r++) {
      const p=8+8*r,length=box.getUint32(p)
      const value=signed?box.getInt32(p+4):box.getUint32(p+4)
      check(length>0 && length+i<=count && (composition || value>0))
      for(const end=i+length;i<end;i++) visit(i,value)
    }
    check(i===count)
  }
  function parse(view,ranges) {
    const movie=children(view)
    check(!movie.get('mvex',true))
    const movieClock=timing(movie.get('mvhd')),unit=movieClock.rate
    let table,mediaClock,edit
    for(const item of movie.all('trak')) {
      const track=children(item),media=children(track.get('mdia')),handler=media.get('hdlr')
      version(handler)
      if(handler.getUint32(8)!==0x76696465) continue // vide
      check(!table)
      table=children(children(media.get('minf')).get('stbl'))
      mediaClock=timing(media.get('mdhd'))
      edit=edits(track)
    }
    check(table)
    const count=samples(table,ranges)
    const values=new Float64Array(count)
    let clock=0
    expand(table.get('stts'),count,false,(i,ticks)=>{
      values[i]=clock
      clock=integer(clock+ticks)
    })
    const offsets=table.get('ctts',true)
    if(offsets) expand(offsets,count,true,(i,d)=>{values[i]=integer(values[i]+d)})
    values.sort()
    // Round the exact rational sum once, including the empty edit.
    // Converting each term to floating-point seconds can lose half a
    // microsecond and even merge neighbouring verification windows.
    check(clock===mediaClock.duration)
    const ticks=BigInt(mediaClock.rate),units=BigInt(unit),den=ticks*units
    const gap=BigInt(edit.gap)*ticks
    const end=edit.duration?BigInt(edit.duration)*ticks:null
    // The movie timescale may be coarser than the track timescale.
    const length=BigInt(clock)*units,movieEnd=BigInt(movieClock.duration)*ticks
    check(gap+length<movieEnd+ticks)
    if(end!==null) check(end<length+ticks && gap+end<=movieEnd)
    for(let i=0;i<count;i++) {
      const delta=integer(values[i]-edit.trim)
      const at=BigInt(delta)*units
      check(delta>=0 && delta<clock && (end===null || at<end))
      const us=integer(Number(((at+gap)*1000000n+den/2n)/den))
      // Distinct, non-overlapping decoder verification windows.
      check(i===0 || us-values[i-1]>4)
      values[i]=us
    }
    return values
  }
  async function read(file) {
    const size=integer(file.size)
    let moov,boxes=0
    const ranges=[]
    async function part(p,n) {
      const data=await file.slice(p,p+n).arrayBuffer()
      check(data.byteLength===n)
      return new DataView(data)
    }
    for(let p=0;p<size;) {
      check(++boxes<=512 && size-p>=8)
      const {type,head,length}=header(await part(p,Math.min(16,size-p)),size-p)
      check(type!=='moof')
      if(type==='moov') {
        check(!moov && length<=maxBytes)
        moov={p:p+head,n:length-head}
      }
      if(type==='mdat') ranges.push([p+head,p+length])
      p+=length
    }
    check(moov && ranges.length)
    return parse(await part(moov.p,moov.n),ranges)
  }
  globalThis.RallyFrameIndex=Object.freeze({read})
  if(typeof WorkerGlobalScope!=='undefined' && self instanceof WorkerGlobalScope) {
    self.onmessage=async({data})=>{
      try {
        const times=await read(data.file)
        self.postMessage(times,[times.buffer])
      } catch {self.postMessage(new Float64Array(0))}
    }
  }
})()
