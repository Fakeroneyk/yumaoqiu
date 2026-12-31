// Worker bundled after hash-wasm's SHA-256 module. No media bytes leave
// this worker. Fixed size reads bound memory even for long recordings.
self.onmessage=async({data:file})=>{
  try {
    const hash=await self.hashwasm.createSHA256()
    const chunk=4*1024*1024
    let last=-1
    for(let i=0;i<file.size;i+=chunk) {
      const end=Math.min(i+chunk,file.size)
      const bytes=new Uint8Array(await file.slice(i,end).arrayBuffer())
      if(bytes.length!==end-i) throw Error('short read')
      hash.update(bytes)
      const progress=Math.floor(100*end/file.size)
      if(progress!==last) self.postMessage({progress})
      last=progress
    }
    self.postMessage({sha:hash.digest('hex')})
  } catch {
    self.postMessage({error:true})
  }
}
