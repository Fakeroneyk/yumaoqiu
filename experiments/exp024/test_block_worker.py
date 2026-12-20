"""The receiver, sender and expected transcript run only on memory streams."""
import hashlib
from io import BytesIO
import json
import struct
import unittest
import weakref

import numpy as np

import block_worker as worker


CONFIG = {"version": "memory"}
SIZE = 320 * 180 * 3
HEADER = struct.Struct(">4sHHBQQ")
TIMER = struct.Struct(">4sQ")


def canonical(x):
    return (json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def frame(n):
    return bytes([n % 11]) * SIZE


def observation(left, right):
    return dict(kind="none", confidence=0, refine=False, reason="memory",
                features={"left": left, "right": right})


def fixture(chunks, shape=(320, 180)):
    """Independent expected wire bytes, including repeats and the last partial block."""
    config = digest(canonical(CONFIG))
    evidence = hashlib.sha256(canonical(["RGB3", *shape, config]))
    request, replies = BytesIO(), BytesIO()
    total = block = 0
    for count in chunks:
        block += 1
        request.write(HEADER.pack(b"RGB3", *shape, count, block, total))
        hashes, results = [], []
        for _ in range(count):
            data = frame(total)
            request.write(data)
            hashes.append(digest(data))
            obs = observation((total-1) % 11, total % 11) if total else None
            if obs is not None:
                results.append(obs)
            evidence.update(canonical([hashes[-1], obs]))
            total += 1
        peak = min(2, total)
        record = dict(version="RGB3", width=shape[0], height=shape[1], config=config,
                      block=block, total=total, comparisons=total-1, end=False,
                      hashes=hashes, results=results, evidence=evidence.hexdigest(),
                      peak_frames=peak, peak_bytes=peak*SIZE)
        replies.write(canonical(record))
    request.write(HEADER.pack(b"RGB3", *shape, 0, block, total) + evidence.digest())
    replies.write(canonical(dict(record, hashes=[], results=[], end=True)))
    return request.getvalue(), replies.getvalue()


class Fragments(BytesIO):
    def readinto(self, target):
        return super().readinto(memoryview(target).cast("B")[:4093])

    def write(self, data):
        return super().write(data[:617])


def compare(a, b):
    return observation(int(a[0, 0, 0]), int(b[0, 0, 0]))


def run(stream, method=compare):
    output = Fragments()
    worker.serve(Fragments(stream), output, CONFIG, method)
    return output.getvalue()


def sent():
    client = worker.Client(320, 180, CONFIG)
    sink = BytesIO()
    client.begin(sink, 2)
    for i in range(2):
        client.send(sink, frame(i))
    return client


class Blocks(unittest.TestCase):
    def test_exact_transcript_and_cross_block_comparisons(self):
        evidence = set()
        for chunks in ([1]*24, [7, 7, 7, 3], [8, 8, 8], [1, 2, 3, 4, 5, 6, 3]):
            wire, expected = fixture(chunks)
            response = run(wire)
            self.assertEqual(response[:-TIMER.size], expected)
            client = worker.Client(320, 180, CONFIG)
            tx, rx = Fragments(), Fragments(response)
            i = 0
            for count in chunks:
                client.begin(tx, count)
                for _ in range(count):
                    view = memoryview(frame(i))
                    ref = weakref.ref(view)
                    start = tx.tell()
                    self.assertEqual(client.send(tx, view), digest(view))
                    self.assertEqual(tx.tell()-start, SIZE)
                    del view
                    self.assertIsNone(ref())
                    i += 1
                self.assertEqual(client.receive(rx)["total"], i)
            client.finish(tx, i)
            self.assertTrue(tx.getvalue() == wire)
            final = client.complete(rx)
            evidence.add(final["evidence"])
            self.assertEqual(final["peak_frames"], 2)
            self.assertEqual(client.sent_bytes, len(wire))
            self.assertEqual(client.received_bytes, len(response))
            self.assertGreater(client.compare_ns, 0)
        self.assertEqual(len(evidence), 1)

    def test_one_frame_and_new_session(self):
        for shape in ((320, 180), (180, 320)):
            request, expected = fixture([1], shape)
            actual = run(request, self.fail)
            self.assertEqual(actual, expected + TIMER.pack(b"TIME", 0))

    def test_read_only_shape_and_lifetime(self):
        refs = []

        def observe(a, b):
            if refs:
                self.assertIsNone(refs[0]())
                self.assertIs(refs[1](), a)
            for image in (a, b):
                self.assertEqual(image.shape, (320, 180, 3))
                self.assertEqual(image.dtype, np.uint8)
                with self.assertRaises(ValueError):
                    image[0, 0, 0] = 0
            refs[:] = [weakref.ref(a), weakref.ref(b)]
            return compare(a, b)

        run(fixture([2, 8, 1, 3], (180, 320))[0], observe)
        self.assertEqual([ref() for ref in refs], [None, None])

    def test_detect_retained_previous_buffer(self):
        leaks = []

        def retain(a, b):
            leaks.append(a[:, :1])
            return compare(a, b)

        with self.assertRaises(ValueError):
            run(fixture([2, 1])[0], retain)

    def test_cut_short_extra_and_wrong_counts(self):
        wire, _ = fixture([1, 1])
        n = HEADER.size + SIZE
        for length in (0, 2, HEADER.size, n-1, n, n+4, 2*n-1, 2*n, len(wire)-1):
            with self.assertRaises(ValueError):
                run(wire[:length])
        for extra in (b"x", frame(7), wire[-57:]):
            with self.assertRaises(ValueError):
                run(wire + extra)
        for offset in (0, 4, 6, 8, 16, 24, n+4, n+16, n+24, 2*n+16, 2*n+24, len(wire)-1):
            bad = bytearray(wire)
            bad[offset] ^= 0x10
            with self.assertRaises(ValueError):
                run(bad)
        rotated = HEADER.pack(b"RGB3", 180, 320, 1, 2, 1)
        with self.assertRaises(ValueError):
            run(wire[:n] + rotated + wire[n+HEADER.size:])

    def test_no_early_reads_and_flush_per_block(self):
        wire, _ = fixture([1, 2])
        reader = Fragments(wire)
        events = []

        class Writer(Fragments):
            def flush(self):
                events.append(("flush", reader.tell()))

        def observe(a, b):
            events.append(("pair", reader.tell()))
            return compare(a, b)

        worker.serve(reader, Writer(), CONFIG, observe)
        header = HEADER.size
        self.assertEqual(events, [("flush", header+SIZE), ("pair", 2*header+2*SIZE),
                                  ("pair", 2*header+3*SIZE), ("flush", 2*header+3*SIZE),
                                  ("flush", len(wire))])

    def test_failed_output_and_oversized_message(self):
        class Stuck(BytesIO):
            def write(self, data):
                return 0

        wire, _ = fixture([2])
        with self.assertRaises(ValueError):
            worker.serve(BytesIO(wire), Stuck(), CONFIG, compare)
        with self.assertRaises(ValueError):
            worker.Client(320, 180, CONFIG).begin(Stuck(), 1)
        with self.assertRaises(ValueError):
            sent().receive(BytesIO(b" "*131072 + b"\n"))
        with self.assertRaises(ValueError):
            sent().receive(BytesIO(b'{"results":'+b'['*12000+b']'*12000+b"}\n"))

    def test_changed_pixel_and_forged_sequence(self):
        wire, replies = fixture([2, 2])
        invalid = bytearray(wire)
        invalid[HEADER.size+37] ^= 1
        with self.assertRaises(ValueError):
            run(invalid)
        first, second, _ = replies.splitlines(keepends=True)
        with self.assertRaises(ValueError):
            sent().receive(BytesIO(second))
        with self.assertRaises(ValueError):
            client = worker.Client(320, 180, {"version": "other"})
            client.begin(BytesIO(), 2)
            for i in range(2):
                client.send(BytesIO(), frame(i))
            client.receive(BytesIO(first))

    def test_worker_io_filter(self):
        for event in ("open", "os.chdir", "os.listdir", "os.scandir", "os.system",
                      "os.startfile", "subprocess.Popen", "socket.__new__", "ctypes.dlopen"):
            with self.assertRaises(ValueError):
                worker._restricted(event, ())

    def test_bad_frame_or_bad_schedule(self):
        for shape in ((True, 180), (320.0, 180), (180, 180), (320, 181)):
            with self.assertRaises(ValueError):
                worker.Client(*shape, CONFIG)
        out = BytesIO()
        for count in (True, -1, 0, 9, 1.0):
            with self.assertRaises(ValueError):
                worker.Client(320, 180, CONFIG).begin(out, count)
        for bad in (frame(0)[:-1], bytearray(SIZE), memoryview(bytearray(SIZE)),
                    memoryview(frame(1)*2)[::2], frame(0)+b"x", None):
            client = worker.Client(320, 180, CONFIG)
            client.begin(out, 1)
            with self.assertRaises(ValueError):
                client.send(out, bad)
        with self.assertRaises(ValueError):
            sent().begin(out, 1)
        with self.assertRaises(ValueError):
            sent().send(out, frame(3))
        with self.assertRaises(ValueError):
            sent().finish(out, 2)

    def test_reject_bad_receipt_and_no_retry(self):
        _, lines = fixture([2])
        line = lines.splitlines(keepends=True)[0]
        data = json.loads(line)
        for key in data:
            with self.subTest(key=key), self.assertRaises(ValueError):
                sent().receive(BytesIO(canonical(dict(data, **{key: None}))))
        for damaged in (b"", line[:-1], b" "+line, b"{}\n", line.replace(b'"block":1', b'"block":true'),
                        line.replace(b'"left":0', b'"left":9'), b'{"total":2,'+line[1:]):
            client = sent()
            with self.assertRaises(ValueError):
                client.receive(BytesIO(damaged))
            with self.assertRaises(ValueError):
                client.receive(BytesIO(line))

    def test_bad_finish_and_bad_timer(self):
        _, lines = fixture([2])
        line, final = lines.splitlines(keepends=True)
        for wrong in (False, 1, 3, 2.0):
            client = sent()
            client.receive(BytesIO(line))
            with self.assertRaises(ValueError):
                client.finish(BytesIO(), wrong)
        timer = TIMER.pack(b"TIME", 500)
        for bad in (b"", line+timer, final, final+timer[:-1], final+timer+b"x",
                    final.replace(b'"total":2', b'"total":1')+timer, final+b"x"+timer[1:]):
            client = sent()
            client.receive(BytesIO(line))
            client.finish(BytesIO(), 2)
            with self.assertRaises(ValueError):
                client.complete(BytesIO(bad))

    def test_malformed_raw_results(self):
        wire, _ = fixture([2])
        for change in ({"confidence": True}, {"features": {"n": False}}, {"refine": 1},
                       {"kind": "illegal"}, {"reason": "bad name"}, {"extra": 0}):
            with self.assertRaises(ValueError):
                run(wire, lambda a, b: dict(compare(a, b), **change))
