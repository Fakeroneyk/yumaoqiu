'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
require('../../components/rl_live/shuttle.js');
const {create} = globalThis.RallyShuttle;

// Pixel centres are at half-integer coordinates. The court line never moves.
function frame(rects = [], bg = 42, width = 320, height = 180) {
  const data = new Uint8ClampedArray(width*height*4);
  for (let i = 0; i < data.length; i += 4) data.set([bg,bg+18,bg,255],i);
  for (const [x,y,a = 5,b = 5,l = 235] of [[20,130,width-40,3], ...rects]) {
    for (let j = y; j < y+b; j++) for (let i = x; i < x+a; i++) {
      data.set([l,l,l,255], (j*width+i)*4);
    }
  }
  return {width,height,data};
}
function none(r) {
  assert.deepEqual(r,{point:null, trail:[], speed:null});
}
function close(a,b) { assert.ok(Math.abs(a-b) < 1e-8, `${a} vs ${b}`); }
function locked() {
  const s = create();
  none(s.push(frame(),0));
  none(s.push(frame([[30,40]]),40));
  close(s.push(frame([[42,56]]),80).speed,500);
  return s;
}

test('native timestamps, full centroid under partial overlap, return and bounded measured trail', () => {
  const s = locked();
  const r = s.push(frame([[44,56]]),100);
  close(r.point.x,46.5/320); close(r.point.y,58.5/180);
  assert.equal(r.point.t,100);
  assert.ok(r.point.confidence > 0 && r.point.confidence <= 1);
  close(r.speed,100);
  assert.deepEqual(r.trail.map(p => p.t),[40,80,100]);
  r.trail[1].x = 0;
  r.point.y = 0;
  const returned = s.push(frame([[20,38]]),150);
  close(returned.speed,600);
  close(returned.trail[1].x,44.5/320);
  close(returned.trail[2].y,58.5/180);
  for (let i = 1; i <= 25; i++) {
    const now = 150+i*40;
    const out = s.push(frame([[20+i*4,38]]),now);
    close(out.speed,100);
    assert.ok(out.trail.length <= 18 && now-out.trail[0].t <= 600);
  }
});

test('no invented points or speed through disappearance and contact with court line', () => {
  const s = locked();
  none(s.push(frame(),120));
  none(s.push(frame([[52,80]]),160));
  const out = s.push(frame([[62,100]]),200);
  assert.deepEqual(out.trail.map(p => p.t),[160,200]);
  none(s.push(frame([[72,128]]),240));
  none(s.push(frame([[82,142]]),280));
});

test('static markings, sparkle, lines, large and dim objects provide no track', () => {
  const s = create();
  for (let i = 0; i < 5; i++) {
    const x = 30+i*10;
    const rects = [[x,40,22,22], [x,70,1,25], [x,110,1,1], [x,150,4,4,120]];
    if (i === 1) rects.push([110,100]);
    none(s.push(frame(rects), i*40));
  }
});

test('pose joints and forearms suppressed, low-visibility joints ignored', () => {
  const s = create();
  const pose = [];
  for (let i = 0; i < 5; i++) {
    const x = 60+i*10;
    const landmark = (y,visibility = 1) => ({x:(x+2)/320, y:(y+2)/180, visibility});
    pose[13] = landmark(10); pose[15] = landmark(60); pose[27] = landmark(155);
    pose[30] = landmark(100,.1);
    const out = s.push(frame([[x,35],[x,60],[x,100],[x,155]]), i*40, [pose]);
    if (i < 2) none(out);
    else close(out.point.y,102.5/180);
  }
});

test('no choice between equally plausible targets or persistent luminous marks', () => {
  for (const targets of [x => [[x,35],[x,85]], x => [[x,40],[x-10,40]]]) {
    const s = create();
    for (let i = 0; i < 5; i++) none(s.push(frame(targets(30+i*10)),i*40));
  }
});

test('jump, seek, timestamp repeat, cut, resize and reset discard continuity', () => {
  for (const [ms,image] of [[10,frame([[52,60]])], [80,frame([[52,60]])], [1200,frame([[52,60]])],
      [120,frame([[52,60]],90)], [120,frame([[52,60]],42,300)]]) {
    const s = locked();
    none(s.push(image,ms));
    none(s.push(frame([[62,60]]),ms+40));
  }
  const s = locked();
  s.reset();
  none(s.push(frame([[52,60]]),120));
  none(s.push(frame([[62,60]]),160));
  close(s.push(frame([[72,60]]),200).speed,250);
});

test('a dark cut with unchanged mean brightness clears the previous trajectory', () => {
  const s = create();
  const at = (t,x,swapped=false) => s.push(frame([
    [0,0,160,180,swapped ? 14 : 4], [160,0,160,180,swapped ? 4 : 14],
    ...(x ? [[x,80]] : [])
  ]),t);
  none(at(0));
  none(at(40,30));
  close(at(80,45).speed,375);
  none(at(120,60,true));
  none(at(160,75,true));
  const out = at(200,90,true);
  close(out.speed,375);
  assert.deepEqual(out.trail.map(p=>p.t),[160,200]);
});

test('a moving shirt logo is suppressed only inside a reliable torso polygon', () => {
  function follow(dx,y,visibility) {
    const s = create();
    let out;
    for (const x of [80,85,90]) {
      const pose = [];
      for (const [id,ox,oy] of [[11,-22,55],[12,22,55],[23,-17,110],[24,17,110]]) {
        pose[id] = {x:(x+ox)/320,y:oy/180,visibility:id===24 ? visibility : 1};
      }
      out = s.push(frame([[x+dx,y]]),(x-80)*8,[pose]);
    }
    return out;
  }
  none(follow(0,80,1));
  close(follow(18,97,1).speed,125); // Inside the bounding box but outside the tapered shirt.
  close(follow(0,80,.1).speed,125);
});

// TEST-329. Two illuminated positions can mimic the beginning of a real
// return. Stop on the second return, and never bridge across rejected points.
function drive(points, step=40) {
  const s=create();
  none(s.push(frame(),0));
  return points.map((p,i)=>s.push(frame(p?[p]:[]),step*(i+1)));
}

for(const [label,a,b] of [
    ['horizontal',[40,50],[60,50]],['diagonal',[140,20],[125,42]],
    ['low displacement',[40,50],[41,50]],['vertical',[40,50],[40,70]]]) {
  test('BUG-488 stop alternating lights without suppressing a first return: '+label,()=>{
    const rows=drive(Array.from({length:24},(_,i)=>i%2?b:a));
    none(rows[0]);
    for(const row of rows.slice(1,3)) close(row.speed,Math.hypot(a[0]-b[0],a[1]-b[1])*25);
    for(const row of rows.slice(3)) none(row);
  });
}

test('BUG-488 suppress noisy endpoints with variable frame intervals, then start cleanly',()=>{
  const s=create();
  none(s.push(frame(),0));
  for(const [i,x] of [40,60,41,59,40,61,41,60,39,59,40,60].entries()) {
    const ms=(i+1)*40+(i%2?6:0);
    const result=s.push(frame([[x,i%3===1?51:50]]),ms);
    if(i>=3) none(result);
  }
  none(s.push(frame([[77,50]]),520));
  const fresh=s.push(frame([[85,50]]),560);
  assert.deepEqual(fresh.trail.map(p=>p.t),[520,560]);
  close(fresh.speed,200);
});

test('M3.28 once-only reversals, ordinary steps and slow motion are retained',()=>{
  for(const xs of [[40,60,80,60,40,20],[80,82,84,85,86,87],[90,100,90,80,70,60],
      [40,60,41,75,115,130],[40,60,80,70,60,50],[40,60,80,60,63,65]]) {
    for(const [i,out] of drive(xs.map(x=>[x,40])).entries()) {
      if(!i) {none(out); continue;}
      close(out.speed,25*Math.abs(xs[i]-xs[i-1]));
      assert.deepEqual(out.trail.map(p=>p.t),xs.slice(0,i+1).map((_,k)=>(k+1)*40));
    }
  }
});

test('M3.28 clearing the detector also clears the old alternating positions',()=>{
  for(const mode of ['reset','repeat','gap','blank','resize','cut']) {
    const s=create();
    none(s.push(frame(),0));
    for(const [i,x] of [40,60,40,60].entries()) s.push(frame([[x,50]]),40*(i+1));
    if(mode==='reset') s.reset();
    const ms=mode==='repeat'?160:mode==='gap'?520:200;
    const view=x=>frame(x?[[x,50]]:[],mode==='cut'?100:42,mode==='resize'?300:320);
    none(s.push(view(),ms));
    none(s.push(view(40),ms+40));
    close(s.push(view(60),ms+80).speed,500);
  }
});

test('M3.28 flashing lights must not mask another moving target',()=>{
  const s=create();
  none(s.push(frame(),0));
  for(const [i,x] of [40,60,40,60,40,60,40,60,40,60].entries()) {
    const points=[[x,50]];
    if(i>=4) points.push([170+i*6,65]);
    const out=s.push(frame(points),(i+1)*40);
    if(i===3 || i===4) none(out);
    if(i>=5) {
      close(out.point.y,67.5/180);
      close(out.speed,150);
      assert.equal(out.trail[0].t,200);
    }
  }
});

test('BUG-489 held frames before or during alternation never restore a blocked reading',()=>{
  for(const xs of [
    [40,60,40,60,60,40,60,40,60,40,60],
    [40,60,60,40,60,60,40,60,60,40,60],
    [40,40,60,60,40,40,60,60,40,60,40,60],
    [40,60,40,60,40,40,40,60,60,60,40,60,40,60]
  ]) {
    let changes=0;
    for(const [i,row] of drive(xs.map(x=>[x,50])).entries()) {
      if(xs[i]!==xs[i-1]) changes++;
      if(changes>=4 || xs[i]===xs[i-1]) none(row);
    }
  }
});

test('BUG-489 another target cannot connect back to a held interfering point',()=>{
  const s=create();
  none(s.push(frame(),0));
  const xs=[[40],[60],[40],[60],[40,90],[60,95],[60,100],[40],[60],[40],[60]];
  for(const [i,points] of xs.entries()) {
    const r=s.push(frame(points.map(x=>[x,50])),40*(i+1));
    if(i===5 || i===6) close(r.speed,125);
    else if(i>=3) none(r);
  }
});

test('BUG-490 moving interference must not restart on a gradual drift of either endpoint',()=>{
  for(const [dx,dy] of [[1,0],[-1,1],[0,1]]) {
    const points=Array.from({length:28},(_,i)=>{
      const t=Math.floor(i/2);
      return [(i%2?60:40)+dx*t,50+dy*t];
    });
    const rows=drive(points);
    for(const row of rows.slice(3)) none(row);
  }
});

test('M3.28 a slow departure cannot drag the interference exclusion with it',()=>{
  for(const dx of [1,-1]) {
    const rows=drive([40,60,40,60,...Array.from({length:16},(_,i)=>60+dx*(i+1))].map(x=>[x,50]));
    for(const row of rows.slice(8)) {
      close(row.speed,25);
      assert.ok(row.trail[0].t>160);
    }
  }
});

test('M3.28 a stationary pause cannot be used as a bridge or an indefinite exclusion',()=>{
  const xs=[40,60,40,60,...Array(11).fill(60),40,60,80];
  const rows=drive(xs.map(x=>[x,50]));
  for(const row of rows.slice(3,16)) none(row);
  assert.deepEqual(rows[16].trail.map(p=>p.t),[640,680]);
  close(rows[17].speed,500);
  const again=drive([40,60,40,40,80,100].map(x=>[x,50]));
  none(again[3]);
  none(again[4]);
  assert.deepEqual(again[5].trail.map(p=>p.t),[200,240]);
});

test('M3.28 a held point cannot carry an exclusion beyond 350 ms or a scene change',()=>{
  for(const mode of ['elapsed','cut']) {
    const s=create();
    none(s.push(frame(),0));
    for(const [i,x] of [40,60,40,60].entries()) s.push(frame([[x,50]]),40*(i+1));
    const bg=mode==='cut'?100:42;
    const at=(x,t)=>s.push(frame([[x,50]],bg),t);
    none(at(60,mode==='cut'?200:480));
    const t=mode==='cut'?240:520;
    none(at(40,t));
    close(at(60,t+40).speed,500);
  }
});

test('BUG-492 a quiet interval in the lights must not pull another track back to them',()=>{
  for(const absent of [1,2,4,6]) {
    const s=create();
    none(s.push(frame(),0));
    const xs=[[40],[60],[40],[60],[40,90],[60,95]];
    for(let i=0;i<absent;i++) xs.push([100+2*i]);
    const restart=xs.length;
    xs.push([40],[60],[40],[60],[40,130],[60,135]);
    for(const [i,points] of xs.entries()) {
      const row=s.push(frame(points.map(x=>[x,50])),(i+1)*40);
      if(i>=5 && i<restart) close(row.speed,i<7?125:50);
      if(i>=restart && i<xs.length-1) none(row);
      if(i===xs.length-1) {
        close(row.speed,125);
        assert.equal(row.trail.length,2);
      }
    }
  }
});

test('M3.28 do not keep an old interference region when no second track is present',()=>{
  const rows=drive([40,60,40,60,70,60,40,20].map(x=>[x,50]));
  none(rows[4]);
  for(const row of rows.slice(5)) assert.ok(row.speed>0);
  const s=create();
  none(s.push(frame(),0));
  const xs=[[40],[60],[40],[60],[40,90],[60,95],[100],[105],[],[40],[60]];
  const moved=xs.map((items,i)=>s.push(frame(items.map(x=>[x,50])),40*(i+1)));
  none(moved[8]);
  none(moved[9]);
  close(moved[10].speed,500);
});
