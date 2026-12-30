"""EXP-027. Local development only. No player, network, audio or archive writes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / '.local'
BIN = ROOT / 'out/app/ddadca0cf491/core/media'
FF = BIN / 'ffmpeg.exe'
FP = BIN / 'ffprobe.exe'
IDS = [f'V{i:02}' for i in range(1, 7)]


class InvalidEvidence(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise InvalidEvidence(reason)


def regular_path(p):
    # Reject redirects anywhere inside the workspace, including Windows junctions.
    for d in (p, *p.parents):
        if d == ROOT:
            return
        require(not (d.lstat().st_file_attributes & 1024), 'redirect')
    raise ValueError('outside workspace')


def digest(p):
    regular_path(p)
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def json_file(p):
    regular_path(p)
    return json.loads(p.read_text(encoding='utf8'))


def execute(cmd):
    proc = subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=300, creationflags=subprocess.CREATE_NO_WINDOW,
                          env={k:v for k,v in os.environ.items() if k.upper() != "FFREPORT"})
    require(not proc.returncode and not proc.stderr.strip(), 'local codec failed')
    return proc.stdout


def timeline(p, silent=False):
    # Include all stream headers so an unexpected audio or cover stream in
    # an output cannot silently pass. Video packets use stream 0 for this set.
    obj = json.loads(execute([FP, '-v', 'error', '-show_entries',
                              'format=start_time:stream=index,codec_type,codec_name,width,height,'
                              'time_base:packet=stream_index,pts' + (':stream_tags:format_tags' if silent else ''),
                              '-of', 'json', p]))
    streams = obj['streams']
    v = streams[0]
    require(v['index'] == 0 and v['codec_type'] == 'video', 'unexpected main stream')
    if silent:
        require(len(streams) == 1 and v['codec_name'] == 'h264'
                and (v['width'], v['height']) == (1280, 720), 'unexpected proxy')
        # Only generic values emitted by the pinned MP4 muxer and encoder.
        require(v['tags'] == {'language':'und', 'handler_name':'VideoHandler',
                              'encoder':'Lavc62.30.100 libx264'} and
                obj['format']['tags'] == {'major_brand':'isom','minor_version':'512',
                                          'compatible_brands':'isomiso2avc1mp41',
                                          'encoder':'Lavf62.13.102'}, 'unexpected metadata')
    n, d = map(int, v['time_base'].split('/'))
    pts = sorted(int(pkt['pts']) for pkt in obj['packets'] if pkt['stream_index'] == 0)
    require(pts and len(set(pts)) == len(pts), 'missing or duplicate timestamps')
    return [round(t*n*1_000_000/d) for t in pts], round(float(obj['format']['start_time'])*1_000_000)


def check_times(src, dest):
    require(len(src) == len(dest) and len(src) > 1 and dest[0] == 0, 'frame count or origin')
    delta = max(abs((s - src[0]) - d) for s, d in zip(src, dest))
    require(delta <= 2, 'shifted presentation time')
    return delta


def identity(p):
    regular_path(p)
    st = p.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def encode(p, out, start):
    execute([FF, '-nostdin', '-v', 'error', '-xerror', '-n', '-ss', str(start), '-i', p,
             '-map', '0:V:0', '-an', '-map_metadata', '-1', '-map_metadata:s:v:0', '-1', '-map_chapters', '-1',
             '-vf', 'trim=start=0:end=60,setpts=PTS-STARTPTS,scale=1280:720',
             '-fps_mode', 'passthrough', '-enc_time_base:v', 'demux', '-c:v', 'libx264',
             '-pix_fmt', 'yuv420p', '-threads', '4', '-preset', 'veryfast', '-crf', '23',
             '-abort_on', 'empty_output_stream', '-f', 'mp4', out])


def window(key, row, batch):
    checked = json_file(LOCAL / 'media' / (key + '.json'))
    require(checked['source'] == row and checked['decode']['passed']
            and row['video']['index'] == 0, 'EXP-001 source')
    name = row['name']
    require(Path(name).name == name and ':' not in name and name.lower().endswith('.mp4'), 'name')
    p = ROOT / '实验视频' / name
    prior = identity(p)
    require(prior[2:] == (row['size'], row['mtime']) and digest(p) == checked['sha256'],
            'source has changed')
    times, first = timeline(p)
    require(len(times) == int(row['video']['nb_frames']), 'original frame count')
    start = int(float(row['video']['duration']) / 2 - 30)
    start_us = times[0] + start * 1_000_000
    keep = [t for t in times if start_us <= t < start_us + 60_000_000]
    require(len(keep) in (3596, 3597), 'unexpected source cadence')
    dst = batch / (key + '.mp4')
    then = time.monotonic()
    encode(p, dst, (start_us - first) / 1_000_000)
    elapsed = round(time.monotonic() - then, 3)
    require(identity(p) == prior and digest(p) == checked['sha256'], 'original changed during run')
    pts, origin = timeline(dst, True)
    require(origin == 0, 'unexpected preview start')
    delta = check_times(keep, pts)
    return dict(id=key, offset_s=start, video_us=times[0], container_us=first,
                source_first_us=keep[0], source_last_us=keep[-1],
                frames=len(keep), delta_us=delta, bytes=dst.stat().st_size,
                digest=digest(dst), seconds=elapsed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--local-development', action='store_true')
    opts = parser.parse_args()
    require(os.name == 'nt', 'Windows required')
    require(digest(FF) == '0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c'
            and digest(FP) == '758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb',
            'tool mismatch')
    regular_path(LOCAL)
    lab = LOCAL / '289-clips'
    lab.mkdir(exist_ok=True)
    regular_path(lab)
    batch = Path(tempfile.mkdtemp(prefix='run-', dir=lab))
    print('batch', batch.name, flush=True)
    if not opts.local_development:
        # Control exercises the same cut, encoder and timestamp comparison.
        p = batch / 'control.mp4'
        execute([FF, '-v', 'error', '-n', '-f', 'lavfi', '-i',
                 'testsrc2=size=160x90:rate=60000/1001:duration=3',
                 '-metadata', 'title=control', '-metadata:s:v:0', 'handler_name=private',
                 '-c:v', 'libx264', '-pix_fmt', 'yuv420p', p])
        src, first = timeline(p)
        dst = batch / 'cut.mp4'
        encode(p, dst, 1)
        pts, _ = timeline(dst, True)
        print('control', len(pts), check_times([t for t in src if t >= first + 1_000_000], pts))
        for invalid in [pts[:-1], [10]+pts[1:], pts[:-1]+[pts[-1]+3]]:
            try:
                check_times(pts, invalid)
            except ValueError:
                continue
            raise AssertionError('invalid control accepted')
        print('PASS cut, decode timeline and negative controls')
        return
    manifest = json_file(LOCAL / 'media/manifest.json')
    require(sorted(manifest) == IDS and len({v['name'] for v in manifest.values()}) == 6,
            'unexpected sample set')
    results = []
    for key in IDS:
        item = window(key, manifest[key], batch)
        results.append(item)
        print(key, item['frames'], item['delta_us'], item['bytes'], flush=True)
    with (batch / 'samples.json').open('x', encoding='utf8') as f:
        json.dump(dict(scope='development-only', script=digest(Path(__file__).resolve()),
                       samples=results), f, indent=2)
    print('PASS source identity, input digest and proxy timestamps')


if __name__ == '__main__':
    try:
        main()
    except InvalidEvidence as err:
        # Never print subprocess arguments or errors containing personal paths.
        raise SystemExit(str(err))
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, IndexError):
        raise SystemExit('local input or codec error')
