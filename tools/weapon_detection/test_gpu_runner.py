import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import run_gpu_trial


class GpuRunnerTests(unittest.TestCase):
    def test_missing_gpu_stops_before_download_or_output_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "new-run"
            fake = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
            with patch.dict(sys.modules, {"torch": fake}), patch.object(sys, "argv", ["run", "--output", str(output)]):
                with patch.object(run_gpu_trial.urllib.request, "urlopen") as download:
                    with self.assertRaisesRegex(RuntimeError, "GPU unavailable"):
                        run_gpu_trial.main()
                    download.assert_not_called()
            self.assertFalse(output.exists())

    def test_checkpoint_mismatch_records_failure_and_never_trains(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "new-run"
            fake = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True, get_device_name=lambda _: "test-gpu"),
                                   __version__="test", version=SimpleNamespace(cuda="test"))
            with patch.dict(sys.modules, {"torch": fake}), patch.object(sys, "argv", ["run", "--output", str(output)]):
                with patch.object(run_gpu_trial.subprocess, "check_output", return_value="test-commit"), \
                     patch.object(run_gpu_trial.subprocess, "run") as run, \
                     patch.object(run_gpu_trial.urllib.request, "urlopen", return_value=io.BytesIO(b"incorrect weights")):
                    with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                        run_gpu_trial.main()
                    self.assertEqual(run.call_count, 1)  # dataset preparation only
                    self.assertIn("fetch_sample.py", run.call_args.args[0][1])
            report = json.loads((output / "run-report.json").read_text())
            self.assertEqual(report["status"], "failed")
            self.assertFalse(report["deployment_ready"])


if __name__ == "__main__":
    unittest.main()
