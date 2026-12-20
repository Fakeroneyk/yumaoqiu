"""Only anonymous RGB and packet-relative pairs may reach the detector."""
import json
import unittest

import worker as w


class Transfer(unittest.TestCase):
    def setUp(self):
        self.data = [bytes([v]) * (320*180*3) for v in [20, 40, 60, 80]]
        self.pairs = [(0, 1), (2, 3)]
        self.request = w.encode(320, 180, self.data, self.pairs)

    def test_independent_of_names_and_times(self):
        pixels, pairs = w.unpack(self.request)
        self.assertEqual([x.shape for x in pixels], [(180, 320, 3)] * 4)
        self.assertEqual(pairs, self.pairs)
        self.assertFalse(pixels[3].flags.writeable)
        self.assertEqual(pixels[2].tobytes(), self.data[2])
        self.assertEqual(len(self.request), sum(map(len, self.data)) + 18)
        transposed, _ = w.unpack(w.encode(180, 320, self.data, self.pairs))
        self.assertEqual(transposed[0].shape, (320, 180, 3))

    def test_maximum_packet(self):
        pairs = [(i, i+1) for i in range(23)]
        data = w.encode(320, 180, self.data*6, pairs)
        self.assertEqual(len(data), 24*320*180*3 + 80)
        self.assertEqual(w.unpack(data)[1], pairs)
        self.assertEqual(len(data), w._LIMIT)
        with self.assertRaises(ValueError):
            w.unpack(data+b"0")

    def test_cached_endpoints(self):
        initial, _ = w.unpack(self.request)
        rows = [self.data[1], bytes(320*180*3), self.data[2]]
        new = w.encode(320, 180, rows, [(0, 1), (1, 2)], [1, 255, 2])
        self.assertEqual(len(new), 17+len(rows[1]))
        with self.assertRaises(ValueError):
            w.unpack(new)
        result, pairs = w.unpack(new, initial)
        self.assertEqual([r.tobytes() for r in result], rows)
        for refs in ([0, 255, 0], [1, 255, 13], [1, 255, 255], [1, 2, 3]):
            with self.assertRaises(ValueError):
                w.unpack(w.encode(320, 180, rows, pairs, refs), initial)
        with self.assertRaises(ValueError):
            w.unpack(self.request, initial)

    def test_invalid_input(self):
        for data in (b"", b"bad!" + self.request[4:], self.request[:-1], self.request+b"0"):
            with self.assertRaises(ValueError):
                w.unpack(data)
        for width, pairs in ((319, self.pairs), (320, [(0, 1)]), (320, [(1, 0), (2, 3)]),
                             (320, [(0, True), (2, 3)]), (320, [(0, 1), (0, 1), (2, 3)])):
            with self.assertRaises(ValueError):
                w.encode(width, 180, self.data, pairs)
        with self.assertRaises(ValueError):
            w.encode(320, 180, self.data[:-1]+[bytearray(self.data[-1])], self.pairs)

    def test_bind_every_frame_pair_and_configuration(self):
        response = w.respond(self.request, {"v": 1}, lambda a, b: int(b[0, 0, 0]-a[0, 0, 0]))
        args = self.request, {"v": 1}
        self.assertEqual(w.receive(response, *args), [20, 20])
        for invalid in (response+b" ", response[:-1], b"{}", b"null"):
            with self.assertRaises(ValueError):
                w.receive(invalid, *args)
        for field in ("request", "config", "hashes", "pairs", "version", "results"):
            reply = json.loads(response)
            reply[field] = [] if type(reply[field]) is list else True
            with self.assertRaises(ValueError):
                w.receive(w.canonical(reply), *args)
        with self.assertRaises(ValueError):
            w.receive(response, self.request, {"v": True})
        with self.assertRaises(ValueError):
            w.receive(response, w.encode(180, 320, self.data, self.pairs), {"v": 1})
