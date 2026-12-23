from __future__ import annotations

import json
import os
import socket
import unittest

from lucifer_engine.instance_lock import InstanceLockError, acquire, read_lock
from tests.support import temp_dir


class InstanceLockTest(unittest.TestCase):
    def test_acquire_and_release(self):
        with temp_dir() as tmp:
            lock = acquire(tmp / "instance.lock")
            self.assertTrue(lock.acquired)
            self.assertEqual(read_lock(tmp / "instance.lock")["pid"], os.getpid())
            lock.release()
            self.assertIsNone(read_lock(tmp / "instance.lock"))

    def test_second_acquire_fails_while_alive(self):
        with temp_dir() as tmp:
            first = acquire(tmp / "instance.lock")
            try:
                with self.assertRaises(InstanceLockError):
                    acquire(tmp / "instance.lock")
            finally:
                first.release()

    def test_stale_lock_from_dead_pid_is_reclaimed(self):
        with temp_dir() as tmp:
            path = tmp / "instance.lock"
            path.write_text(
                json.dumps(
                    {
                        "pid": 999_999_999,
                        "hostname": socket.gethostname(),
                        "startedAt": 1,
                    }
                )
            )
            lock = acquire(path)
            self.assertTrue(lock.acquired)
            lock.release()

    def test_foreign_host_lock_is_aged_out_not_pid_probed(self):
        with temp_dir() as tmp:
            path = tmp / "instance.lock"
            path.write_text(
                json.dumps(
                    {"pid": os.getpid(), "hostname": "some-other-host", "startedAt": 1}
                )
            )
            # The pid belongs to this process, but the lock is from another
            # host: it must be considered stale by age, not by probing our pid.
            lock = acquire(path, stale_ms=0)
            self.assertTrue(lock.acquired)
            lock.release()

    def test_allow_multi_instance_env_disables(self):
        with temp_dir() as tmp:
            os.environ["LUCIFER_ALLOW_MULTI_INSTANCE"] = "1"
            try:
                lock = acquire(tmp / "instance.lock")
                self.assertFalse(lock.acquired)
                self.assertFalse((tmp / "instance.lock").exists())
            finally:
                del os.environ["LUCIFER_ALLOW_MULTI_INSTANCE"]


if __name__ == "__main__":
    unittest.main()
