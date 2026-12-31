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
