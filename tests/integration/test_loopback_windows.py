"""Opens the default output device for loopback capture for a second and reads its name and format.
Plays nothing and loads no model."""

import sys
import threading
import time
import unittest


@unittest.skipUnless(sys.platform == "win32", "WASAPI loopback is Windows only")
class DefaultOutput(unittest.TestCase):
    def test_the_default_output_device_opens_and_gives_its_name_and_format(self):
        found = {}

        def run():
            # COM is initialized on the thread that records, as the recorder's thread does.
            from booknar import loopback
            source = loopback.open_default()
            try:
                found.update(name=source.name, rate=source.rate, channels=source.channels, bits=source.bits,
                             float32=source.float32)
                source.start()
                time.sleep(1.0)
                found["packets"] = source.packets()
            finally:
                source.close()

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(30)
        self.assertTrue(found.get("name"), found)
        self.assertIn(found["bits"], (16, 24, 32))
        self.assertGreater(found["rate"], 0)
        self.assertGreater(found["channels"], 0)
        self.assertTrue(found["float32"], f"{found['name']} gives {found['bits']}-bit samples")
        for at_s, frames, data in found["packets"]:
            self.assertGreater(frames, 0)
            self.assertTrue(data is None or len(data) == frames * found["channels"] * 4)
            self.assertLess(at_s, 5.0)


if __name__ == "__main__":
    unittest.main()
