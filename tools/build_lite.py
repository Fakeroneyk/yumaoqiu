"""Bundle the offline single-game UI without media, user drafts or paths."""
import base64
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "羽迹简版.html"


def build():
    page = (ROOT / NAME).read_text(encoding="utf-8")
    for kind, files in (("style", ["components/rl_lite/lite.css"]),
                        ("script", ["components/rl_lite/ledger.js",
                                    "components/rl_lite/motion.js", "components/rl_lite/digits.js",
                                    "components/rl_lite/score.js", "components/rl_lite/lite.js"])):
        sources = []
        for file in files:
            original = (f'<link rel="stylesheet" href="{file}">' if kind == "style"
                        else f'<script defer src="{file}"></script>')
            body = (ROOT / file).read_text(encoding="utf-8")
            if page.count(original) != 1 or f"</{kind}" in body.lower():
                raise ValueError(file)
            sources.append("'sha256-" + base64.b64encode(sha256(body.encode()).digest()).decode() + "'")
            block = f"<{kind}>" + body + f"</{kind}>"
            if kind == "script":
                page = page.replace(original, "").replace("</body>", block + "\n</body>")
            else:
                page = page.replace(original, block)
        page = page.replace(f"{kind}-src 'self' file:", f"{kind}-src " + " ".join(sources))
    payload = page.encode()
    version = sha256(payload).hexdigest()
    folder = ROOT / "out" / "lite" / version[:12]
    for part in (ROOT / "out", folder.parent, folder):
        if part.is_symlink() or part.is_junction() or part.resolve() != part:
            raise ValueError("output location")
        part.mkdir(exist_ok=True)
    target = folder / NAME
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(payload)
    if target.is_symlink() or target.read_bytes() != payload:
        raise ValueError("output differs")
    print(target.relative_to(ROOT).as_posix(), version)


if __name__ == "__main__":
    build()
