'use strict'
// Offline experimental long-lived process. stdin = 9 RGBA planes per job, stdout = one JSON line.
// No image bytes or paths are written to stdout. Pose candidates remain in the local experiment.
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')
const {createHash}=require('node:crypto')
const {W,H,planeBytes,tiles,pixels,globalPose}=require('./geometry.cjs')
const root=path.resolve(__dirname,'../..')
const modelDir=path.join(root,'rallylens/models')
const hash=data=>createHash('sha256').update(data).digest('hex')
const known={
  'tf.min.js':'300dfae273d20b4046f46a06d735688f03675a807561e9bcb5f664eb2f3d2831',
  'wasm.js':'691bbec0ef8b5a7f17f212e9c5d85832030f90d030b46e99acb4dea1fb16f009',
  'plain.wasm':'70a5d516060464e5269f01c74bac1772d6b8ab6cb612acf16b5cdaf61f78d892',
  'simd.wasm':'77ebb28a6d34f371dbbf2086b7f2de8994acd8ea5a3cf1fa24d2c26c840cac7b',
  'movenet.json':'7d1875fc5508a0e094de7f4c6a9ab8037680fde8f1c8780da9b09d966983ae7a'
}
const weightsHash='19828492d4a69c2e08915916c70f4d22c421c3b59152dfa5601834fc54f54118'
function asset(file){
  const bytes=fs.readFileSync(path.join(modelDir,file))
  if(hash(bytes)!==known[file])throw Error('asset integrity')
  return bytes
}
async function load(){
  globalThis.fetch=undefined
  const begin=performance.now()
  for(const f of Object.keys(known))asset(f)
  const tf=require(path.join(modelDir,'tf.min.js')), wasm={}
  const approved=new Set(['fs','os','path','perf_hooks'])
  const dependencies=k=>{
    if(k==='@tensorflow/tfjs-core')return tf
    if(!approved.has(k))throw Error('unexpected dependency')
    return require(k)
  }
  // The local UMD wasm build expects tfjs-core. Bind it to the existing pinned TFJS bundle.
  vm.compileFunction(asset('wasm.js').toString('utf8'),
    ['exports','require','module','__filename','__dirname'])(
    wasm,dependencies,{exports:wasm},path.join(modelDir,'wasm.js'),modelDir)
  wasm.setWasmPaths(Object.fromEntries([['','plain'],['-simd','simd'],['-threaded-simd','simd']]
    .map(([k,v])=>['tfjs-backend-wasm'+k+'.wasm',path.join(modelDir,v+'.wasm')])))
  tf.env().set('WASM_HAS_MULTITHREAD_SUPPORT',false)
  if(!(await tf.setBackend('wasm')))throw Error('WASM unavailable')
  await tf.ready()
  const meta=JSON.parse(asset('movenet.json').toString('utf8'))
  const {weights,paths}=meta.weightsManifest[0]
  const bytes=Buffer.concat(paths.map(f=>fs.readFileSync(path.join(modelDir,f))))
  if(hash(bytes)!==weightsHash)throw Error('weights integrity')
  const model=await tf.loadGraphModel(tf.io.fromMemory({
    modelTopology:meta.modelTopology,signature:meta.signature,weightSpecs:weights,
    weightData:bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.length)}))
  const source=fs.readFileSync(path.join(root,'羽迹-v1.0-交互Demo.html'))
  if(hash(source)!=='f2bc9dc4408110311296741380a8891f66e3f7bd4f1a41ab186039663c3796c1')
    throw Error('demo integrity')
  const text=source.toString('utf8')
  const helpers=text.slice(text.indexOf("const $=s=>document.getElementById('ws'+s)"))
  const pose=vm.compileFunction(helpers.split('\n').find(l=>l.startsWith('const mean='))+'\n'+
    helpers.slice(helpers.indexOf('function pose('),helpers.indexOf('async function frame('))+
    '\nreturn pose')()
  function infer(rgbx){
    return tf.tidy(()=>{
      const input=tf.tensor3d(rgbx,[H,W,4],'int32').slice([0,0,0],[H,W,3]).expandDims(0)
      const raw=model.execute(input)
      if(raw.shape.join()!=='1,6,56')throw Error('model shape')
      const values=Array.from(raw.dataSync())
      if(!values.every(Number.isFinite))throw Error('non-finite output')
      return pose(values,W,H,rgbx)
    })
  }
  const coldMs=performance.now()-begin
  infer(new Uint8Array(H*W*4))
  const warmMs=performance.now()-begin-coldMs
  send({backend:tf.getBackend(),simd:await tf.env().getAsync('WASM_HAS_SIMD_SUPPORT'),
    tfjs:tf.version.tfjs,node:process.version,weightsHash,coldMs,warmMs,tensors:tf.memory()})
  return {infer,tf}
}
function send(item){process.stdout.write(JSON.stringify(item)+'\n')}
async function main(){
  const {infer,tf}=await load()
  const batch=Buffer.alloc(9*planeBytes)
  let filled=0
  for await(const part of process.stdin){
    let cursor=0
    while(cursor<part.length){
      const n=part.copy(batch,filled,cursor)
      cursor+=n
      filled+=n
      if(filled!==batch.length)continue
      const frames=[]
      for(let i=0;i<9;i++){
        const data=batch.subarray(i*planeBytes,(i+1)*planeBytes)
        const frame={}
        for(const tile of tiles){
          const start=performance.now()
          const rgbx=pixels(data,tile)
          const converted=performance.now()
          const found=infer(rgbx)
          const finish=performance.now()
          frame[tile.view]={prepMs:converted-start,inferMs:finish-converted,
            people:found.map(p=>globalPose(p,tile))}
        }
        frames.push(frame)
      }
      send({frames,tensors:tf.memory()})
      filled=0
    }
  }
  if(filled)throw Error('incomplete batch')
}
main().catch(()=>{console.error('EXP007_WORKER_ERROR');process.exitCode=1})
