"""Crash a synthetic continuation test after its first durable copy checkpoint."""
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/core"))
import rl_ingest as imp

work = Path.cwd()
if (not work.is_relative_to(ROOT / ".local/109a-ingest")
        or work.parent.name != "test_killed_copy" or work.name != "work"):
    raise SystemExit(2)


def crash(stage, done, total):
    if stage == "copy" and 0 < done < total:
        os._exit(73)


selection = imp.prepare(str(work.parent / "来源" / "本机 录像.mp4"))
with patch.object(imp, "_wait"), patch.object(imp.media, "check"), patch.object(imp, "_BLOCK", 16384):
    imp.ingest(selection, "managed", lambda: False, crash, lambda _: sys.exit(3))
raise SystemExit(4)
