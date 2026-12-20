"""Expected events for TEST-225A, independent of the archive and connection."""
from contextlib import closing

from test_transactions import Case, files, running
from rl_camera.detector import Detector
from rl_timeline import sequential


class ScanCase(Case):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Both pinned 025A sources have zero rotation. Keep only reference
        # events, never images, live sources, task results or archive grants.
        cls.references = {}
        for path, video in cls.examples:
            with files._file(path) as source, closing(Detector(video, 0)) as detector:
                count = sequential.decode(source, video, detector.push, running)
                if count != len(video):
                    raise AssertionError("incomplete reference decode")
                cls.references[video.fingerprint] = detector.finish()
