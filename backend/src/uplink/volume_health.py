"""Keep storage stalls off the HTTP probe threads."""

import os
import tempfile
import threading
import time


class VolumeHealth:
    def __init__(self, root):
        self.root = root
        self.last_success = None

    def ready(self):
        last = self.last_success
        return last is not None and time.monotonic() - last < 20

    def check(self):
        try:
            with tempfile.TemporaryFile(dir=self.root) as probe:
                probe.write(b"uplink")
                probe.flush()
                os.fsync(probe.fileno())
        except OSError:
            self.last_success = None
        else:
            self.last_success = time.monotonic()

    def run(self):
        # One blocked syscall must never create a queue of waiting probes.
        while True:
            self.check()
            time.sleep(5)

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="volume-health").start()
