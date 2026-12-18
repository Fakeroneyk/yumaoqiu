"""Exercise the hidden packaged window with synthetic picker and late list delivery."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT/"tools"))
from roundtrip import fixture, sha, TEMP
from bundle_check import verify_bundle


def main():
    if not __debug__:
        raise ValueError("assertions required")
    apps = ROOT/"out/app"
    bundle = apps/(apps/"current").read_text().strip()
    meta = verify_bundle(bundle)
    TEMP.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="window-",dir=TEMP))
    print(base.relative_to(ROOT),flush=True)
    evidence = dict(build=meta["build"], manifest=sha(bundle/"bundle.json"), script=sha(Path(__file__)),
                    fixture=sha(Path(__file__).with_name("LibraryWindow.cs")), selector="synthetic-return", list_delays_ms=[18000,26500],
                    status="started", runs=[])
    client = base/"client"
    client.mkdir()
    (base/"private").mkdir()
    origin = base/"private"/"合成 片段.mp4"
    src = fixture()["hevc"]
    shutil.copyfile(src,origin)
    env = {k:os.environ[k] for k in ("WINDIR","SystemRoot")}
    env.update(TEMP=str(base),TMP=str(base),PATH=str(Path(env["WINDIR"])/"System32"))
    try:
        for file,digest in meta["files"].items():
            if file.startswith("core/") or file.endswith(".dll"):
                target = client/file
                target.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(bundle/file,target)
                assert sha(target)==digest
        compiler = Path(env["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([compiler, "/nologo","/platform:x64","/utf8output","/codepage:65001",
                        "/warnaserror","/langversion:5","/out:Window.exe","/r:System.Drawing.dll",
                        "/r:System.Windows.Forms.dll","/r:Microsoft.Web.WebView2.Core.dll",
                        "/r:Microsoft.Web.WebView2.WinForms.dll",Path(__file__).with_name("LibraryWindow.cs")],
                       check=True, timeout=30, cwd=client)
        for action in ("import","reopen"):
            r = subprocess.run([client/"Window.exe",bundle/"RallyLens.exe",action],cwd=base,env=env,
                               stdin=subprocess.DEVNULL,capture_output=True,
                               timeout=125,creationflags=subprocess.CREATE_NO_WINDOW)
            ok = r.returncode == 0 and not r.stderr and r.stdout.strip()==b"PASS "+action.encode("ascii")
            evidence["runs"].append(dict(action=action,code=r.returncode,passed=ok))
            print(action,r.returncode, r.stderr.decode("ascii","replace")[:110],flush=True)
            assert ok
            managed = base/"work/archive/videos"/sha(src)/"source.mp4"
            assert sha(managed)==sha(origin)==sha(src)
        verify_bundle(bundle,meta)
        evidence["status"]="pass"
    finally:
        report=base/"result.json"
        report.write_text(json.dumps(evidence,indent=2)+"\n",encoding="utf8",newline="\n")
        print(sha(report))


if __name__ == "__main__":
    main()
