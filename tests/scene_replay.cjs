'use strict'
// EXP-003. Replay frozen pose observations only. Does not infer ground truth.
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')
const crypto=require('node:crypto')
const assert=require('node:assert/strict')
const root=path.resolve(__dirname,'..')
const read=f=>fs.readFileSync(path.resolve(root,f),'utf8')
const hash=f=>crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex')
const versions=['羽迹-v1.0-交互Demo.html','out/v1.1/羽迹-v1.1-交互Demo.html']
function fragments(file){
 const page=read(file), start=page.indexOf("const $=s=>document.getElementById('ws'+s)")
 assert.ok(start>0)
 const s=page.slice(start,page.indexOf('</script>',start))
 const names=['const mean=','const mid=','const span=','function point(']
 const helpers=names.map(x=>s.split('\n').find(l=>l.startsWith(x))).join('\n')
 const classify=s.slice(s.indexOf('function classify('),s.indexOf('function fmt('))
 return {s,run:new vm.Script(helpers+'\n'+classify+'\nclassify(seg);seg.type')}
}
const pair=versions.map(fragments)
const counts=[[0,0,0,0],[0,0,0,0]]
let frames=0, people=0, both=0, visible=0,far=0
for(let n=1;n<=6;n++){
 const k='V0'+n,summary=JSON.parse(read('.local/vision/'+k+'.json'))
 assert.equal(summary.stamp.demo,hash(path.join(root,versions[0])))
 assert.match(summary.evidence,new RegExp('^'+k+'-[0-9]+$'))
 const dir=path.join(root,'.local','vision',summary.evidence)
 assert.equal(hash(path.join(dir,'raw.json')),summary.exportSha256)
 assert.equal(hash(path.join(dir,'preview.mp4')),summary.proxySha256)
 const data=JSON.parse(read(path.join(dir,'raw.json')))
 assert.equal(data.netPercent,50)
 assert.equal(data.segments.length,9)
 for(const src of data.segments){
  assert.equal(src.frames.length,9)
  assert.equal(src.override,undefined)
  for(const f of src.frames){
   frames++;visible+=Number(!!f.people.length);people+=f.people.length
   both+=f.people.filter(p=>p.feet===2).length
  }
  pair.forEach(({run},j)=>{
    const seg=structuredClone(src)
    const type=run.runInNewContext({seg,$:()=>({value:'50'})},{timeout:500})
    if(!j){assert.equal(type,src.type);far+=Number(!!seg.far)}
    counts[j][type]++
  })
 }
}
console.log({frames,visible,people,both,far,counts})
assert.deepEqual([frames,visible,people,both,far],[486,474,578,561,0])
assert.deepEqual(counts,[[46,0,0,8],[54,0,0,0]])
const s=pair[1].s
const owner=new vm.Script(s.slice(s.indexOf('function ownerAt('),s.indexOf('function eligible('))+'\nownerAt(8)?.id')
const segments=[{id:1,start:0,end:8},{id:2,start:8,end:16}]
for(const [add,want] of [[null,2],[{id:3,start:6,end:14,fine:true},3],
 [{id:4,start:7,end:9,override:3},4],[{id:5,start:6,end:11,override:2},undefined]]){
 if(add)segments.push(add)
 for(const list of [segments,segments.slice().reverse()])assert.equal(owner.runInNewContext({segments:list}),want)
}
console.log('PASS: verified 6 sample exports, 6 proxies, 54 paired windows, 8 interval cases. No accuracy claim.')
