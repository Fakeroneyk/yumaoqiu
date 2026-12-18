'use strict'
// Replay only cached observations. The frozen D1 rules produce hypotheses, not labels.
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')
const {createHash}=require('node:crypto')
const {isDeepStrictEqual:equal}=require('node:util')
const {tiles,fuse}=require('./geometry.cjs')
const root=path.resolve(__dirname,'../..')
const read=file=>fs.readFileSync(file)
const hash=data=>createHash('sha256').update(data).digest('hex')
const digest=file=>hash(read(file))
const demo='50a7e59689a92aba62e99b2be4939f5b74ddff9e8bd63ef73530636da7acd914'
const cuts=[50,55,60,65,70,75,80]
const profiles={F:'F',C:'C',FC:'FC',raw:'FCLR',FCLR:'FCLR'}
function check(ok,label){if(!ok)throw Error(label)}
function rules(){
  const page=read(path.join(root,'out/v1.1/羽迹-v1.1-交互Demo.html'))
  check(hash(page)===demo,'D1 integrity')
  const src=page.toString('utf8'), start=src.indexOf("const $=s=>document.getElementById('ws'+s)")
  const text=src.slice(start,src.indexOf('</script>',start))
  const helpers=['const mean=','const mid=','const span=','function point('].map(k=>
    text.split('\n').find(l=>l.startsWith(k))).join('\n')
  const functions=text.slice(text.indexOf('function link('),text.indexOf('function fmt('))
  const make=vm.compileFunction(helpers+'\n'+functions+'\nreturn {link,classify}',['$'])
  let value=50
  const {link,classify}=make(()=>({value}))
  return {link,classify(seg,cut){value=cut;classify(seg)}}
}
function validate(job,key,index,targets){
  check(job.key===key&&job.index===index&&job.file===key+'-'+index+'.json','sequence')
  check(targets?.length===9&&equal(job.targets,targets)&&targets.every((t,i)=>
    Number.isFinite(t)&&t>0&&(!i||t>targets[i-1])),'prior targets')
  check(job.pts?.length===9&&job.pts.every((p,i)=>Number.isSafeInteger(p)&&p%1001===0&&
    Math.abs(p-targets[i]*60000)<=500.5+1e-7&&(!i||p>job.pts[i-1])),'source PTS')
}
function verify(id){
  check(/^run-\d+$/.test(id),'run identifier')
  const dir=path.join(root,'.local/exp007',id)
  const header=read(path.join(dir,'run.json')), status=JSON.parse(header), keys=status.keys
  check(status.experiment==='EXP-007'&&status.complete===true,'incomplete run')
  check(keys.length>=1&&new Set(keys).size===keys.length&&keys.every(k=>/^V0[1-6]$/.test(k))&&
    status.windows.length===9*keys.length,'run shape')
  for(const f of ['run.py','worker.cjs','geometry.cjs'])
    check(status.code[f]===digest(path.join(__dirname,f)),'producer version')
  const data=[],priorHashes={}
  for(const key of keys){
    const prior=read(path.join(root,'.local/vision',key+'.json'))
    priorHashes[key]=hash(prior)
    const {windows}=JSON.parse(prior)
    check(windows.length===9,'prior windows')
    for(let i=0;i<9;i++){
      const job=status.windows[data.length]
      validate(job,key,i,windows[i].times)
      const payload=read(path.join(dir,job.file))
      check(hash(payload)===job.sha256&&payload.length===job.size,'observation integrity')
      const {frames,...meta}=JSON.parse(payload)
      check(Object.keys(meta).every(k=>equal(meta[k],job[k]))&&frames.length===9,'observation metadata')
      for(const frame of frames){
        check(equal(Object.keys(frame).sort(),['C','F','L','R']),'views')
        for(const {view} of tiles){
          const v=frame[view]
          check(v.people.length<=6&&v.people.every(p=>p.view===view&&p.k.length===17&&
            [p.foot,p.x,p.y,p.h,p.score,...p.box,...p.col,...p.k.flat()].every(Number.isFinite))&&
            [v.prepMs,v.inferMs].every(n=>Number.isFinite(n)&&n>=0),'model output')
        }
      }
      data.push({...job,frames})
    }
  }
  const stamps={demo,priorHashes,run:hash(header),aggregate:digest(__filename)}
  return {dir,status,data,stamps}
}
const sum=seq=>seq.reduce((a,b)=>a+b,0)
const count=(seq,fn)=>seq.filter(fn).length
function timings(seq){
  const sorted=seq.slice().sort((a,b)=>a-b)
  const q=p=>sorted[Math.ceil(seq.length*p)-1]
  return {mean:sum(seq)/seq.length,p50:q(.50),p95:q(.95),sum:sum(seq)}
}
function costs(data){
  const frames=data.flatMap(j=>j.frames)
  const view={},profilesMs={}
  for(const {view:k} of tiles){
    const list=frames.map(f=>f[k])
    view[k]={prep:timings(list.map(v=>v.prepMs)),infer:timings(list.map(v=>v.inferMs)),
      detections:sum(list.map(v=>v.people.length)),capFrames:count(list,v=>v.people.length===6)}
  }
  for(const [name,views] of Object.entries(profiles)){
    profilesMs[name]=timings(frames.map(f=>sum([...views].map(k=>f[k].prepMs+f[k].inferMs))))
  }
  return {view,profilesMs,maxResidualMs:Math.max(...data.flatMap(j=>j.pts.map((p,i)=>Math.abs(p/60-j.targets[i]*1000)))),
    decodeSec:timings(data.map(j=>j.decodeSec)),requestSec:timings(data.map(j=>j.requestSec)),
    evidenceBytes:sum(data.map(j=>j.size))}
}
function select(frame,name,views){
  const raw=[...views].flatMap(key=>frame[key].people)
  if(views.length===1)return {kept:raw,removed:0,ambiguous:0}
  if(name==='raw'){
    const priority=p=>p.score-(p.edge?.2:0)
    return {kept:raw.slice().sort((a,b)=>priority(b)-priority(a)||a.view.localeCompare(b.view,'en')),
      removed:0,ambiguous:0}
  }
  return fuse(raw)
}
function replay(job,name,views,d1){
  const frames=job.frames.map(f=>select(f,name,views))
  const seg={last:0,frames:[]}
  frames.forEach(({kept},i)=>d1.link(seg,{t:job.pts[i]/60000,people:kept.map(p=>({...p}))}))
  const byCut={}
  for(const cut of cuts){
    d1.classify(seg,cut)
    const far=p=>p.feet>0&&p.foot<cut/100
    const near=p=>p.feet>0&&p.foot>=cut/100
    byCut[cut]={type:seg.type,far:Number(seg.far>0),both:Number(seg.near>0&&seg.far>0),
      feetFar:sum(frames.map(({kept})=>count(kept,far))),
      feetBothFrames:count(frames,({kept})=>kept.some(far)&&kept.some(near))}
  }
  const people=frames.flatMap(f=>f.kept)
  return {key:job.key,index:job.index,seen:count(frames,f=>f.kept.length>0),
    people:people.length,double:count(people,p=>p.feet===2),none:count(people,p=>p.feet===0),
    edge:count(people,p=>p.edge),removed:sum(frames.map(f=>f.removed)),
    ambiguous:sum(frames.map(f=>f.ambiguous)),ambiguousFrames:count(frames,f=>f.ambiguous>0),
    unstable:Number(new Set(cuts.map(c=>byCut[c].type)).size>1),
    changedSides:Number(new Set(cuts.map(c=>byCut[c].both)).size>1),byCut}
}
function totals(windows){
  const result={windows:windows.length,counts:{}}
  for(const k of ['seen','people','double','none','edge','removed','ambiguous','ambiguousFrames','unstable','changedSides']){
    result[k]=sum(windows.map(w=>w[k]))
  }
  for(const cut of cuts){
    const rows=windows.map(w=>w.byCut[cut])
    const stats={types:[0,1,2,3].map(type=>count(rows,w=>w.type===type))}
    for(const k of ['far','both','feetFar','feetBothFrames'])stats[k]=sum(rows.map(w=>w[k]))
    stats.candidateWithConflict=count(windows,w=>w.byCut[cut].type>0&&w.ambiguous>0)
    stats.candidateWithEdge=count(windows,w=>w.byCut[cut].type>0&&w.edge>0)
    result.counts[cut]=stats
  }
  return result
}
function main(id){
  const {dir,status,data,stamps}=verify(id)
  const d1=rules()
  const report={stamps,costs:costs(data),totals:{},bySource:{},details:{}}
  report.fixedTensorCounts=data.every(j=>equal(j.tensors,status.worker.tensors))
  for(const [name,views] of Object.entries(profiles)){
    const windows=data.map(job=>replay(job,name,views,d1))
    report.details[name]=windows
    report.totals[name]=totals(windows)
    report.bySource[name]=Object.fromEntries(status.keys.map(k=>[k,totals(windows.filter(w=>w.key===k))]))
  }
  const bytes=Buffer.from(JSON.stringify(report))
  const file=path.join(dir,'aggregate-'+stamps.aggregate.slice(0,12)+'.json')
  if(fs.existsSync(file))check(hash(bytes)===digest(file),'replay mismatch')
  else fs.writeFileSync(file,bytes,{flag:'wx'})
  console.log('Verified windows',data.length,'run SHA256',stamps.run,'report SHA256',hash(bytes))
  for(const [k,v] of Object.entries(report.totals)){
    const {counts,...summary}=v
    console.log(k,JSON.stringify(summary))
    for(const c of cuts)console.log(c,JSON.stringify(counts[c]))
  }
  console.log('Timings',JSON.stringify(report.costs),'stable tensors',report.fixedTensorCounts)
}
if(require.main===module){
  try{main(process.argv[2])}
  catch(err){console.error('Replay rejected',err.message.match(/^[a-zA-Z0-9 ]{1,40}$/)?.[0]||err.name); process.exitCode=1}
}
module.exports={rules,validate,verify,replay,totals}
