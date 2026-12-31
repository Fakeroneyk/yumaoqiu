'use strict';

// Offline, frame-local measurements only. Velocity is used for association, never for drawing.
(() => {
  const empty = () => ({ point: null, trail: [], speed: null });
  const limbs = [[11,13], [13,15], [12,14], [14,16], [23,25], [25,27], [24,26], [26,28]];

  // Only mask a convex torso. A crossed or flattened set of joints is unreliable.
  function insideTorso(x, y, corners) {
    let direction = 0;
    for (let i = 0; i < 4; i++) {
      const a = corners[i], b = corners[(i+1)%4], c = corners[(i+2)%4];
      const dx = b.x-a.x, dy = b.y-a.y;
      const turn = dx*(c.y-a.y)-dy*(c.x-a.x);
      if (!turn || turn*direction < 0 || turn*(dx*(y-a.y)-dy*(x-a.x)) < 0) return false;
      direction = turn;
    }
    return true;
  }

  function onPlayer(x, y, poses, w, h) {
    const visible = p => p && Number.isFinite(p.x) && Number.isFinite(p.y) &&
      (p.visibility ?? 1) >= .4 && (p.presence ?? 1) >= .4;
    for (const pose of poses) {
      if (!Array.isArray(pose)) continue;
      const a = pose[11], b = pose[12];
      const torso = [a,b,pose[24],pose[23]];
      if (torso.every(visible) && insideTorso(x/w,y/h,torso)) return true;
      const span = visible(a) && visible(b) ? Math.hypot((a.x-b.x)*w, (a.y-b.y)*h) : 0;
      const radius = Math.max(5, Math.min(w,h)*.015, span*.19);
      for (const p of pose) {
        if (visible(p) && Math.hypot(p.x*w-x, p.y*h-y) < radius) return true;
      }
      for (const [i,j] of limbs) {
        const p = pose[i], q = pose[j];
        if (!visible(p) || !visible(q)) continue;
        const dx = (q.x-p.x)*w, dy = (q.y-p.y)*h;
        const u = x-p.x*w, v = y-p.y*h;
        const f = Math.max(0, Math.min(1, (dx*u+dy*v)/(dx*dx+dy*dy || 1)));
        if (Math.hypot(u-f*dx, v-f*dy) < radius) return true;
      }
    }
    return false;
  }

  function create() {
    let w, h, last, gray, previous, bright, queue, candidates, track;
    let recent, flashing;
    const distance = (a,b) => Math.hypot(a.x-b.x, a.y-b.y);
    const seeds = new Uint32Array(12288);
    function reset() {
      last = null;
      recent = [];
      flashing = null;
      candidates = [];
      track = [];
    }
    reset();

    // Seed on positive differences, then measure the whole bright component. A slow
    // shuttle's newly uncovered edge alone would bias its centre and speed.
    function detect(data, t, poses) {
      let count = 0, changes = 0, total = 0, lighter = 0, darker = 0;
      const size = w*h, limit = Math.max(10, Math.max(w,h)*.023);
      for (let i = 0, p = 0; i < size; ++i, p += 4) {
        const r = data[p], g = data[p+1], b = data[p+2];
        const l = gray[i] = (r+g+g+b) >> 2;
        const d = l-previous[i];
        total += Math.abs(d);
        if (Math.abs(d) >= 32) changes++;
        if (d >= 8) lighter++;
        if (d <= -8) darker++;
        bright[i] = l >= 150 && r >= 125 && g >= 135 && (b >= 96 || r+g >= 380) ? 1 : 0;
        if (bright[i] && d >= 32 && count < seeds.length) seeds[count++] = i;
      }
      if (last === null || changes > size*.14 || total > size*14 || count === seeds.length) return null;
      // A dim cut can swap whole regions without changing the mean brightness.
      if (lighter+darker > size*.6 && Math.min(lighter,darker) > size*.18) return null;

      const found = [];
      for (let s = 0; s < count; s++) {
        const start = seeds[s];
        if (!bright[start]) continue;
        let n = 1, sx = 0, sy = 0, x0 = w, y0 = h, x1 = 0, y1 = 0, fresh = 0;
        queue[0] = start;
        bright[start] = 0;
        for (let k = 0; k < n; k++) {
          const i = queue[k], x = i%w, y = (i/w)|0;
          sx += x; sy += y;
          x0 = Math.min(x0,x); x1 = Math.max(x1,x);
          y0 = Math.min(y0,y); y1 = Math.max(y1,y);
          if (gray[i]-previous[i] >= 32) fresh++;
          for (let dy = -1; dy <= 1; dy++) {
            for (let dx = -1; dx <= 1; dx++) {
              const j = i+dy*w+dx;
              if (x+dx >= 0 && x+dx < w && bright[j]) {
                bright[j] = 0;
                queue[n++] = j;
              }
            }
          }
        }
        const a = x1-x0+1, b = y1-y0+1;
        if (n < 4 || fresh < n*.12 || n < a*b*.35 || Math.max(a,b) > Math.min(limit,3*Math.min(a,b)) ||
            !x0 || !y0 || x1 === w-1 || y1 === h-1) continue;
        const x = sx/n+.5, y = sy/n+.5;
        if (!onPlayer(x,y,poses,w,h)) found.push({ x,y,t,n });
        if (found.length > 16) return null;
      }
      return found;
    }

    // A repeated image can contain the same light but no positive difference.
    // Retain interference evidence briefly, never a position for drawing.
    function held(p) {
      if (!p) return false;
      const i = Math.floor(p.y)*w+Math.floor(p.x);
      return previous[i] >= 150 && Math.abs(previous[i]-gray[i]) < 32;
    }

    function excludeLights(points) {
      if (!flashing) return points;
      const {a,b,radius} = flashing;
      const next = points.filter(p => distance(p,a) <= radius);
      const same = points.filter(p => distance(p,b) <= radius);
      // Follow slight camera drift only when the two positions alternate.
      // Following successive points at the same end would erase slow motion.
      if (next.length === 1 && !same.length) {
        flashing = {a:b, b:next[0], radius:Math.min(2.5, .4*distance(next[0],b))};
      } else if (!next.length && !same.length && !held(b)) {
        // A separate moving target can outlast a brief interruption of the
        // lights. Do not let its track jump back to them when they reappear.
        // This never refreshes the 350 ms expiry of the last actual flash.
        if (!points.length || !track.length) flashing = null;
      }
      return points.filter(p => !next.includes(p) && !same.includes(p));
    }

    // A-B-A alone may be a real return. Suppress A-B-A-B only. The tolerance
    // is in processed pixels, capped relative to the step for small motions.
    function repeated(q) {
      if (recent.length === 3) {
        const [a,b,c] = recent;
        const radius = Math.min(2.5, .4*distance(c,q));
        if (radius > 0 && distance(c,a) <= Math.min(2.5, .4*distance(b,c)) &&
            distance(q,b) <= radius) {
          flashing = {a:c,b:q,radius};
          recent = [];
          return true;
        }
        recent.shift();
      }
      recent.push(q);
      return false;
    }

    function push(image, ms, poses = []) {
      const {width, height, data} = image || {};
      if (!Number.isFinite(ms) || ms < 0 || !Number.isSafeInteger(width) || !Number.isSafeInteger(height) ||
          width < 1 || height < 1 || width*height > 4096*2160 || data?.length !== width*height*4) {
        reset();
        return empty();
      }
      if (width !== w || height !== h) {
        reset();
        w = width; h = height;
        gray = new Uint8Array(w*h);
        previous = new Uint8Array(w*h);
        bright = new Uint8Array(w*h);
        queue = new Uint32Array(w*h);
      }
      const dt = ms-last;
      if (dt < 1 || dt > 350) reset();
      let current = detect(data, ms, poses || []);
      [previous, gray] = [gray, previous];
      last = ms;
      if (!current) {
        // A cut or an unreliable frame invalidates even a stationary light.
        flashing = null;
        recent = [];
        candidates = [];
        track = [];
        return empty();
      }
      // A held frame is not a new observation. Expire from the last
      // actual detection, even if every individual frame gap was shorter.
      if (flashing && ms-flashing.b.t > 350) flashing = null;
      if (recent.length && ms-recent.at(-1).t > 350) recent = [];
      current = excludeLights(current);
      const reach = Math.max(w,h)*Math.min(.36, .025+dt*.0045);
      const prior = track[track.length-2];
      let best, second = 0;
      for (const p of candidates) for (const q of current) {
        const dx = q.x-p.x, dy = q.y-p.y, dist = Math.hypot(dx,dy);
        const ratio = Math.min(p.n,q.n)/Math.max(p.n,q.n);
        if (dist < 1 || dist > reach || ratio < .35) continue;
        if (dist > Math.sqrt(q.n) && previous[Math.floor(p.y)*w+Math.floor(p.x)] >= 150) continue;
        const f = prior ? dt/(p.t-prior.t) : 0;
        const error = prior ? Math.hypot(dx-(p.x-prior.x)*f, dy-(p.y-prior.y)*f) : dist;
        // Prefer consistent motion, but permit a sharp return at impact.
        const score = .4+.3*ratio+.3*Math.max(0,1-error/reach);
        if (!best || score > best.score) {
          second = best?.score || 0;
          best = { p,q,score,dist };
        } else second = Math.max(second,score);
      }
      if (!best || best.score-second < .09) {
        // Keep a separate short sequence across held frames. A gap always
        // breaks the drawable path, even when a light is still present.
        if (current.length || !held(recent.at(-1))) {
          if (candidates.length || current.length !== 1) recent = [];
          if (current.length === 1 && repeated(current[0])) current = [];
        }
        candidates = current;
        track = [];
        return empty();
      }
      const {p,q,score,dist} = best;
      if (recent.at(-1) !== p) recent = [p];
      if (repeated(q)) {
        candidates = [];
        track = [];
        return empty();
      }
      candidates = [q];
      if (!track.length) track.push(p);
      track.push(q);
      while (track.length > 18 || ms-track[0].t > 600) track.shift();
      const norm = v => ({x:v.x/w, y:v.y/h, t:v.t});
      return {point:{...norm(q), confidence:score}, trail:track.map(norm), speed:dist*1000/dt};
    }
    return { reset, push };
  }
  globalThis.RallyShuttle = Object.freeze({create});
})();
