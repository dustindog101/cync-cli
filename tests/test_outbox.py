from __future__ import annotations

import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from cync_cli import backend, outbox


def job(label, device="a", command="set", **values):
    return {"label": label, "device": device, "command": command, "values": values}


class OutboxTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patcher = patch.dict(os.environ, {"CYNC_HOME": home.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_all(self, *jobs):
        for item in jobs:
            outbox.add(item)
        ran = []
        outbox.drain(lambda item: ran.append(item["label"]))
        return ran

    def test_only_jobs_that_cannot_matter_are_skipped(self):
        red, blue = [255, 0, 0], [0, 0, 255]
        on, off = job("on", on=True), job("off", on=False)
        cases = (
            ([job("red", on=True, rgb=red), job("blue", on=True, rgb=blue)], ["blue"]),
            ([job("10", brightness=10), job("20", brightness=20), job("30", brightness=30)], ["30"]),
            ([job("40", brightness=40), job("blue", on=True, rgb=blue)], ["40", "blue"]),
            ([job("red 40", brightness=40, rgb=red), off, on], ["red 40", "on"]),
            ([job("red 40", brightness=40, rgb=red), job("0", brightness=0)], ["red 40", "0"]),
            ([job("+10", brightness_step=10), job("+10", brightness_step=10)], ["+10", "+10"]),
            ([on, job("toggle", toggle=True)], ["on", "toggle"]),
            ([job("100", brightness=100), job("fade", command="fade", brightness=10, duration=5)], ["100", "fade"]),
            ([job("fade", command="fade", brightness=10, duration=5), job("50", brightness=50)], ["50"]),
            ([job("40", brightness=40), job("other", device="b", brightness=50)], ["40", "other"]),
        )
        for jobs, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(self.run_all(*jobs), expected)

    def test_concurrent_workers_keep_order_and_never_overlap(self):
        for number in range(6):
            outbox.add(job(str(number), brightness_step=number))
        ran, active, overlaps = [], [], []
        def run(item):
            active.append(item)
            if len(active) > 1: overlaps.append(item)
            ran.append(item["label"])
            if item["label"] == "2": outbox.add(job("late", brightness_step=9))
            active.pop()
        workers = [threading.Thread(target=outbox.drain, args=(run,)) for _ in range(4)]
        for worker in workers: worker.start()
        for worker in workers: worker.join(10)
        self.assertEqual(ran, ["0", "1", "2", "3", "4", "5", "late"])
        self.assertEqual(overlaps, [])

    def test_stale_jobs_are_reported_instead_of_sent(self):
        outbox.add(job("red", on=True))
        with patch.object(outbox.time, "time", return_value=outbox.time.time() + outbox.MAX_AGE + 1):
            outbox.drain(lambda item: self.fail("stale job ran"))
        self.assertIn("not sent", outbox.take_failure()["message"])
        self.assertIsNone(outbox.take_failure())

    def test_one_failure_does_not_block_the_rest_and_cancellation_is_silent(self):
        ran = []
        def run(item):
            ran.append(item["label"])
            if item["label"] == "bad": raise backend.BackendError("CANCELLED", "stopped")
        outbox.add(job("bad", brightness_step=1)); outbox.add(job("good", brightness_step=1))
        outbox.drain(run)
        self.assertEqual(ran, ["bad", "good"])
        self.assertIsNone(outbox.take_failure())

    def test_queue_files_are_private(self):
        outbox.add(job("red", on=True))
        path = next(outbox._directory().glob("*.json"))
        self.assertEqual((path.stat().st_mode & 0o777, path.parent.stat().st_mode & 0o777), (0o600, 0o700))


if __name__ == "__main__":
    unittest.main()
