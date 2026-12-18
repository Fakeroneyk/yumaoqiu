"""EXP-002 offline usability probe. No web access, no training labels, no writes to source media.

Requires the EXP-001 local manifest, FFmpeg with CUDA decode, Node + Playwright, Chrome and psutil.
Each original video contributes nine disjoint eight-second excerpts. The unchanged v1.0 demo
samples the center six seconds of each excerpt, with nine probes per window.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import psutil

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "实验视频"
LOCAL = ROOT / ".local"
CACHE = LOCAL / "vision"
DEMO = ROOT / "羽迹-v1.0-交互Demo.html"
EXPECTED = "f2bc9dc4408110311296741380a8891f66e3f7bd4f1a41ab186039663c3796c1"
N = 9
FPS = 15
WIDTH = 8

# The only page opened is the original v1.0 file. Playwright intercepts HTTP(S)
# in addition to browser offline mode. No browser profile or credentials reused.
BROWSER = r"""
const {chromium} = require('playwright')
const {pathToFileURL} = require('node:url')
const fs = require('node:fs')
;(async()=>{
  const [demo, clip, out] = process.argv.slice(1)
  const browser = await chromium.launch({channel:'chrome',headless:true,
    args:['--disable-background-networking','--disable-component-update','--disable-sync']})
  try {
    const blocked=[], errors=[]
    const ctx = await browser.newContext({offline:true,serviceWorkers:'block'})
    await ctx.route(/^https?:/i, route=>{blocked.push('http');return route.abort()})
    const page=await ctx.newPage()
    page.on('pageerror', e=>errors.push(e.name))
    await page.goto(pathToFileURL(demo).href+'#workspace')
    const t=performance.now()
    await page.locator('#videoInput').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('wsStatus').innerText.startsWith('快速抽样完成')||
      document.getElementById('wsError').innerText.length>0, null, {timeout:120000})
    const scanMs=Math.round(performance.now()-t)
    const err=await page.locator('#wsError').textContent()
    if(err || blocked.length || errors.length) throw Error(JSON.stringify({err, blocked, errors}))
    const download=page.waitForEvent('download')
    await page.locator('#wsExport').click()
    await (await download).saveAs(out)
    console.log(JSON.stringify({chrome:browser.version(),playwright:require('playwright/package.json').version,
      backend:await page.locator('#wsBackend').textContent(),scanMs,httpAttempts:blocked.length}))
  }finally{await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1})
"""


def digest(file):
    with file.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def write_json(path, data):
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    tmp.replace(path)


def run(args, cwd=ROOT, timeout=180):
    child_env = os.environ.copy()
    if not child_env.get("NODE_PATH"):
        bundled = (Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules")
        if bundled.is_dir():
            child_env["NODE_PATH"] = str(bundled)
    result = subprocess.run(args, cwd=cwd, env=child_env, capture_output=True, text=True,
                            encoding="utf8", errors="replace", timeout=timeout)
    if result.returncode:
        # Do not emit the command, the original video path or its metadata.
        (CACHE/"last-error.log").write_text(result.stderr, encoding="utf8")
        raise RuntimeError(f"{args[0]} returned {result.returncode}. See .local/vision/last-error.log")
    return result.stdout.strip()


class ResourceSampler:
    """Peak sum of per-process RSS (shared pages may be counted twice), whole-GPU usage."""

    def __init__(self):
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)
        self.peak = 0
        self.vram = []

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()

    def sample(self):
        owner = psutil.Process()
        last = -10
        while not self.stop.is_set():
            mem = 0
            try:
                children = owner.children(recursive=True)
            except psutil.Error:
                children = []
            for proc in [owner, *children]:
                try:
                    mem += proc.memory_info().rss
                except psutil.Error:
                    pass
            self.peak=max(mem, self.peak)
            if time.monotonic()-last>=1:
                last=time.monotonic()
                try:
                    output=subprocess.check_output(["nvidia-smi","--id=0","--query-gpu=memory.used",
                                                   "--format=csv,noheader,nounits"],timeout=4)
                    self.vram.append(int(output.strip()))
                except (OSError, subprocess.SubprocessError, ValueError):
                    pass
            self.stop.wait(.25)

    def report(self):
        return dict(peakRssMiB=round(self.peak/2**20, 1),
                    gpuBoardStartMiB=self.vram[0] if self.vram else None,
                    gpuBoardPeakMiB=max(self.vram, default=None))


def verify_mp4(clip, seconds):
    data = json.loads(run(["ffprobe","-v","error","-show_entries",
                           "stream=codec_name,width,height,avg_frame_rate,nb_frames,duration",
                           "-of","json",clip]))
    if len(data["streams"])!=1:
        raise ValueError("Unexpected number of streams")
    stream=data["streams"][0]
    if (stream["codec_name"]!="h264" or stream["width"]!=960 or stream["height"]!=540 or
        stream["avg_frame_rate"]!="15/1" or int(stream["nb_frames"])!=seconds*FPS or
        abs(float(stream["duration"])-seconds)>1e-4):
        raise ValueError("Proxy dimensions, frame count or duration mismatch")


def prepare(source, starts, folder):
    fragments=[]
    for i,start in enumerate(starts):
        fragment=folder/f"part-{i}.mp4"
        # Source is a constant-rate 4K HEVC 10-bit camera recording in this batch.
        run(["ffmpeg","-v","error","-hide_banner","-nostdin","-xerror","-hwaccel","cuda",
             "-hwaccel_output_format","cuda","-ss",f"{start:.6f}","-i",source,
             "-map","0:v:0","-map_metadata","-1","-map_chapters","-1","-write_tmcd","off",
             "-vf","fps=15,hwdownload,format=p010le,scale=960:540:flags=fast_bilinear,format=yuv420p",
             "-an","-frames:v",str(FPS*WIDTH),"-c:v","libx264","-preset","ultrafast",
             "-g","15","-bf","0","-b:v","2M","-n",fragment])
        verify_mp4(fragment,WIDTH)
        fragments.append(fragment)
    listing = folder/"parts.txt"
    listing.write_text("".join(f"file '{piece.name}'\n" for piece in fragments),encoding="ascii")
    proxy = folder/"preview.mp4"
    run(["ffmpeg","-v","error","-nostdin","-xerror","-f","concat","-safe","1",
         "-i",listing,"-c","copy","-n",proxy],cwd=folder)
    verify_mp4(proxy,WIDTH*N)
    return proxy


def summarize(raw, starts):
    if len(raw["segments"])!=N or raw["netPercent"]!=50 or raw.get("marks"):
        raise ValueError("Expected an unedited fast scan with nine windows and a 50% split")
    records=[]
    for i,(seg,origin) in enumerate(zip(raw["segments"],starts,strict=True)):
        shift=origin-WIDTH*i
        frames=seg["frames"]
        if (len(frames)!=9 or seg["start"]!=i*WIDTH+1 or seg["end"]!=i*WIDTH+7 or
            seg.get("override") is not None or seg["type"] not in range(4)):
            raise ValueError("Window mismatch or edited classification")
        if any(abs(f["t"]-(seg["start"]+6*(j+.22)/9))>.00001 for j,f in enumerate(frames)):
            raise ValueError("Unexpected sample timestamp")
        persons=[p for f in frames for p in f["people"]]
        records.append(dict(start=round(seg["start"]+shift,3),end=round(seg["end"]+shift,3),
                       times=[round(f["t"]+shift,3) for f in frames],
                       type=seg["type"],reason=seg["reason"],near=seg["near"],far=seg["far"],
                       framesWithPeople=sum(bool(f["people"]) for f in frames),people=len(persons),
                       bothAnkles=sum(p["feet"]==2 for p in persons)))
    return records


def execute(key, meta, stamp, force):
    source=MEDIA/meta["name"]
    if (source.parent.resolve()!=MEDIA.resolve() or source.is_symlink() or
        source.stat().st_size!=meta["size"] or source.stat().st_mtime_ns!=meta["mtime"]):
        raise ValueError("Source changed or not local")
    if meta["video"]["pix_fmt"]!="yuv420p10le" or meta["video"]["avg_frame_rate"]!="60000/1001":
        raise ValueError("This probe only covers the EXP-001 camera format")
    duration=float(meta["video"]["duration"])
    if duration<WIDTH*N:
        raise ValueError("Not enough source duration for disjoint windows")
    starts=[round(duration*(i+.5)/N-WIDTH/2,6) for i in range(N)]
    summary=CACHE/f"{key}.json"
    source_id=hashlib.sha256(json.dumps(meta,sort_keys=True).encode()).hexdigest()
    if summary.is_file() and not force:
        prior=json.loads(summary.read_text(encoding="utf8"))
        if prior["sourceId"]==source_id and prior["stamp"]==stamp:
            print(key,"cached",flush=True)
            return
    folder=CACHE/f"{key}-{time.time_ns()}"
    folder.mkdir()
    started=time.monotonic()
    with ResourceSampler() as usage:
        proxy=prepare(source,starts,folder)
        prepared=time.monotonic()
        export=folder/"raw.json"
        info=json.loads(run(["node","-e",BROWSER,DEMO,proxy,export]))
        raw=json.loads(export.read_text(encoding="utf8"))
        records=summarize(raw,starts)
    if source.stat().st_size!=meta["size"] or source.stat().st_mtime_ns!=meta["mtime"]:
        raise ValueError("Source changed during scan")
    elapsed=time.monotonic()-started
    metrics={k:sum(rec[k] for rec in records) for k in ("framesWithPeople","people","bothAnkles")}
    counts=Counter(r["type"] for r in records)
    metrics.update(windows=[counts[i] for i in range(4)],
                   processingSeconds=round(elapsed,3),proxySeconds=round(prepared-started,3),
                   evidenceBytes=sum(f.stat().st_size for f in folder.iterdir()),**usage.report(),**info)
    write_json(summary,dict(key=key,stamp=stamp,sourceId=source_id,evidence=folder.name,
                            proxySha256=digest(proxy),exportSha256=digest(export),
                            metrics=metrics,windows=records))
    print(key,metrics,flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--only",choices=[f"V{i:02}" for i in range(1,7)])
    cli.add_argument("--force",action="store_true",help="New run folder, preserves earlier source evidence")
    args=cli.parse_args()
    CACHE.mkdir(exist_ok=True,parents=True)
    if digest(DEMO)!=EXPECTED:
        raise SystemExit("v1.0 demo changed")
    versions=dict(script=digest(Path(__file__)),demo=EXPECTED,
                  ffmpeg=run(["ffmpeg","-version"]).splitlines()[0],node=run(["node","-v"]))
    manifest=json.loads((LOCAL/"media/manifest.json").read_text(encoding="utf8"))
    if set(manifest)!={f"V{i:02}" for i in range(1,7)}:
        raise SystemExit("Unexpected EXP-001 manifest")
    for key,item in sorted(manifest.items()):
        if not args.only or args.only==key:
            execute(key,item,versions,args.force)
