'use strict'
// Optional real observation check takes two run identifiers. Prints only aggregate counts.
const assert=require('node:assert/strict')
const path=require('node:path')
const {spawnSync}=require('node:child_process')
const {isDeepStrictEqual:equal}=require('node:util')
const {W,H,planeBytes,tiles,pixels,globalPose,iou,duplicate,fuse}=require('./geometry.cjs')
const {rules,validate,verify,replay,totals}=require('./aggregate.cjs')
function synthetic(){
  const make=(view,x=.5,confidence=.8,score=.8)=>({
    view,x,y:.5,h:.4,score,foot:.7,feet:2,edge:false,box:[x-.1,.3,x+.1,.7],
    k:Array.from({length:17},(_,i)=>[x,.3+i*.02,confidence]),col:[0,0,0]
  })
  const p=make('F'),same=make('F'),q=make('C',.507),other=make('L',.7),weak=make('R',.501,.1)
  const clipped={...make('R',.5,.8,.91),edge:true}
  assert.equal(iou(p,same),1)
  assert.equal(duplicate(p,same),false)
  assert.equal(duplicate(p,q),true)
  assert.equal(duplicate(p,other),false)
  assert.equal(duplicate(p,weak),false)
  const cross=make('R',.59)
  assert.ok(iou(cross,p)>.3&&!duplicate(cross,p))
  assert.equal(fuse([cross,p]).ambiguous,1)
  assert.equal(fuse([p,weak]).ambiguous,1)
  assert.deepEqual(fuse([p,clipped]).kept,[p])
  const test=[p,q,other]
  assert.deepEqual(fuse(test),fuse(test.slice().reverse()))
  assert.equal(fuse(test).removed,1)
  assert.equal(fuse(test).kept.length,2)
  assert.equal(fuse([p,same]).kept.length,2)
  const wrongJoints={...q,k:q.k.map(([x,y,c])=>[x,y+.25,c])}
  assert.equal(duplicate(p,wrongJoints),false)
  assert.equal(globalPose(p,tiles[1]).foot,.6)
  assert.equal(globalPose(p,tiles[2]).x,.25)
  assert.equal(globalPose(p,tiles[3]).x,.75)
  assert.equal(globalPose({...p,box:[.01,.5,.4,.65]},tiles[1]).edge,true)
  assert.equal(globalPose({...p,box:[.01,.5,.4,.65]},tiles[2]).edge,false)
  assert.throws(()=>pixels(Buffer.alloc(1),tiles[0]),/frame size/)
  const rgba=Buffer.alloc(planeBytes),stride=2*W*4
  rgba[0]=3;rgba[4]=10;rgba[stride]=8;rgba[stride+4]=27
  rgba[(H/2)*stride]=64
  rgba[(H/2)*stride+W*2]=130
  rgba[(H/2)*stride+W*4]=192
  assert.deepEqual(tiles.map(tile=>pixels(rgba,tile)[0]),[12,130,64,192])
  const pts=Array.from({length:9},(_,i)=>(i+1)*1001),targets=pts.map(p=>p/60000)
  const job={key:'V01',index:4,file:'V01-4.json',pts,targets}
  const testJob=obj=>validate({...job,...obj},job.key,job.index,targets)
  testJob({})
  assert.throws(()=>testJob({index:3}),/sequence/)
  assert.throws(()=>testJob({file:'../file'}),/sequence/)
  assert.throws(()=>testJob({pts:pts.slice(1)}),/PTS/)
  assert.throws(()=>testJob({pts:pts.map(p=>p+1001)}),/PTS/)
  assert.throws(()=>testJob({targets:targets.slice().reverse()}),/prior targets/)
  assert.throws(()=>verify('../file'),/run identifier/)
  const d1=rules()
  const seg={last:0,frames:[]}
  for(let i=0;i<9;i++)d1.link(seg,{t:i*.66,people:[make('F',.45+(i%2)*.1)]})
  d1.classify(seg,50)
  assert.equal(seg.far,0)
  assert.equal(seg.type,0)
  d1.classify(seg,75)
  assert.equal(seg.near,0)
  assert.equal(seg.type,0)
  const worker=input=>spawnSync(process.execPath,[path.join(__dirname,'worker.cjs')],{input,timeout:25000})
  const good=worker(Buffer.alloc(0)),bad=worker(Buffer.alloc(16))
  assert.equal(good.status,0)
  assert.equal(JSON.parse(good.stdout).backend,'wasm')
  assert.equal(bad.status,1)
  assert.match(bad.stderr.toString(),/EXP007_WORKER_ERROR/)
  assert.equal(bad.stdout.toString().trim().split('\n').length,1)
  console.log('Synthetic geometry, source time, one-sided motion and worker checks passed')
}
function compare(a,b){
  const one=verify(a),two=verify(b),d1=rules()
  let pairs=0
  const views=['F','C','L','R']
  for(const job of two.data){
    const ref=one.data.find(r=>r.key===job.key&&r.index===job.index)
    assert.ok(ref&&equal(ref.pts,job.pts),'unmatched source times')
    for(let i=0;i<job.frames.length;i++){
      for(const k of views){
        assert.ok(equal(ref.frames[i][k].people,job.frames[i][k].people),'observations differ')
        pairs++
      }
    }
  }
  const profiles={F:'F',C:'C',FC:'FC',raw:'FCLR',FCLR:'FCLR'}
  const all={}
  for(const [k,views] of Object.entries(profiles)){
    const list=one.data.map(j=>replay(j,k,views,d1))
    all[k]=list
    const row=totals(list)
    console.log(k,'by source: detections, removed, ambiguous, both at 55 60 65 70, category changes across cutoffs')
    for(const key of one.status.keys){
      const r=totals(list.filter(w=>w.key===key))
      console.log(key,r.people,r.removed,r.ambiguous,...[55,60,65,70].map(c=>r.counts[c].both),r.unstable)
    }
    assert.equal(row.counts[50].far,0)
    if(k==='FCLR')assert.equal(row.people+row.removed,totals(all.raw).people)
  }
  for(const c of [55,60,65]){
    const diffs=['F','FC','raw'].map(k=>all[k].filter((r,i)=>r.byCut[c].type!==all.FCLR[i].byCut[c].type).length)
    console.log('Differences from four-view fused at',c,'vs F FC raw',...diffs)
  }
  const frames=one.data.flatMap(job=>job.frames)
  for(const keys of ['F','FC','FCLR']){
    const observations=frames.flatMap(f=>fuse([...keys].flatMap(k=>f[k].people)).kept)
    const outside=observations.filter(p=>p.x<.25||p.x>=.75)
    const far=observations.filter(p=>p.feet>0&&p.foot<.60)
    const lateral=outside.filter(p=>p.feet>0&&p.foot<.60)
    console.log(keys,'outside center half',outside.length,'of',observations.length,
      'outside for observed ankle above 60%',lateral.length,'of',far.length)
  }
  console.log('Rechecked paired model outputs',pairs,'exactly equal. Not a validation of quality.')
}
try{
  synthetic()
  if(process.argv.length>2)compare(process.argv[2],process.argv[3])
}catch(err){
  console.error('Check failed',err.name,'line',err.stack.match(/checks\.cjs:(\d+)/)?.[1])
  process.exitCode=1
}
