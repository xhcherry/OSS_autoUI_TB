import unittest
from unittest.mock import patch

from ai_scan.core import run_scan


class RunScanExitTest(unittest.TestCase):
    def _run(self, done_values, returncode=0):
        with patch.object(run_scan.sys, "argv", ["run_scan", "--rounds", "1"]), \
                patch.object(run_scan, "_run_once", return_value=returncode), \
                patch.object(run_scan, "_done", side_effect=done_values), \
                patch.object(run_scan, "_expected", return_value=1), \
                patch.object(run_scan, "_pending", return_value=0), \
                patch.object(run_scan, "_log"):
            return run_scan.main()

    def test_complete_page_and_successful_child_returns_zero(self):
        self.assertEqual(0, self._run([0, 1], returncode=0))

    def test_incomplete_page_returns_nonzero(self):
        self.assertEqual(1, self._run([0, 0, 0], returncode=0))

    def test_failed_child_is_not_accepted_as_complete(self):
        self.assertEqual(1, self._run([0, 1, 1], returncode=2))

    def test_pending_reduction_counts_as_progress(self):
        with patch.object(run_scan.sys, "argv", ["run_scan", "--rounds", "4"]), \
                patch.object(run_scan, "_run_once", return_value=0) as run_once, \
                patch.object(run_scan, "_done", return_value=0), \
                patch.object(run_scan, "_expected", return_value=1), \
                patch.object(run_scan, "_pending", side_effect=[10, 9, 9, 8, 8, 7, 7, 6]), \
                patch.object(run_scan, "_log"), \
                patch.object(run_scan.time, "sleep"):
            self.assertEqual(1, run_scan.main())
            self.assertEqual(4, run_once.call_count)


if __name__ == "__main__":
    unittest.main()
