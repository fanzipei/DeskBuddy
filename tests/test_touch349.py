import json
import unittest

from touch349.pc.protocol import Decoder


class Touch349ProtocolTests(unittest.TestCase):
    def packet(self, **changes):
        item = dict(v=1, type="button", id=1, seq=1, source="touch", ms=123)
        item.update(changes)
        return (json.dumps(item, ensure_ascii=False) + "\n").encode()

    def test_every_fragment_boundary(self):
        data = self.packet()
        for boundary in range(1, len(data)):
            decoder = Decoder()
            self.assertEqual(decoder.feed(data[:boundary]), [])
            self.assertEqual(decoder.feed(data[boundary:])[0]["id"], 1)

    def test_combined_and_one_byte_packets(self):
        data = self.packet(id=1) + self.packet(id=2, seq=2) + self.packet(id=3, seq=3)
        decoder = Decoder()
        results = []
        for byte in data:
            results += decoder.feed(bytes([byte]))
        self.assertEqual([item["id"] for item in results], [1, 2, 3])
        self.assertEqual(len(Decoder().feed(data)), 3)

    def test_invalid_input(self):
        for change in ({"id":4}, {"id":True}, {"seq":0}, {"seq":True},
                       {"source":"fake"}, {"ms":-1}, {"v":2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Decoder().feed(self.packet(**change))
        with self.assertRaises(ValueError):
            Decoder().feed(b"x" * 4097)

    def test_test_source_remains_explicit(self):
        self.assertEqual(Decoder().feed(self.packet(source="selftest"))[0]["source"], "selftest")


if __name__ == "__main__":
    unittest.main()
