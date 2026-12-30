"""Compile every current shell/launcher source without publishing or running a bundle."""
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from host import ROOT, CSC, entry, execute, fresh, require, sha

SDK = ROOT/".local/deps/microsoft.web.webview2.1.0.4402.50.nupkg"
SDK_SHA = "ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b"


def compile_host(run):
    desktop = ROOT/"src/desktop"
    launcher = ROOT/"src/launcher"
    files = sorted(desktop.glob("*.cs")) + sorted(launcher.glob("*.cs"))
    require({"CoreClient.cs", "CameraClient.cs", "CameraPage.cs", "CameraProtocol.cs",
             "CameraFrameImage.cs", "StudioWindow.cs", "Program.cs"} <= {f.name for f in files}, "shell inputs")
    manifest = launcher/"app.manifest"
    web = [ROOT/"src/ui"/name for name in ("index.html", "app.css", "app.js")]
    sources = [*files, manifest, *web]
    before = {s.relative_to(ROOT).as_posix(): sha(s) for s in sources}
    blob = SDK.read_bytes()
    require(sha256(blob).hexdigest() == SDK_SHA, "sdk")
    refs = ["System.Drawing.dll", "System.Windows.Forms.dll"]
    with ZipFile(BytesIO(blob)) as sdk:
        for role in ("Core", "WinForms"):
            name = "Microsoft.Web.WebView2."+role+".dll"
            with (run/name).open("xb") as output:
                output.write(sdk.read("lib/net462/"+name))
            refs.append(name)
    # This check does not create a signed inventory or an application directory.
    execute(run, "compile", [CSC, "/nologo", "/platform:x64", "/langversion:5", "/warnaserror",
                             "/utf8output", "/codepage:65001", "/optimize+", "/target:winexe",
                             "/out:CompileOnly.exe", "/win32manifest:"+str(manifest),
                             *["/r:"+name for name in refs],
                             *["/resource:"+str(f)+","+f.name for f in web], *files])
    require(before == {s.relative_to(ROOT).as_posix(): sha(s) for s in sources}, "changed")
    print("compile-only", len(files), "C# files", sha256(json.dumps(before, sort_keys=True).encode()).hexdigest())


if __name__ == "__main__":
    entry()
    with ExitStack() as pins:
        compile_host(fresh(pins))
