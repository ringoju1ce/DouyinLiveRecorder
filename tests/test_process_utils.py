import importlib.util
import signal
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location(
    'process_utils', Path(__file__).resolve().parents[1] / 'src/process_utils.py'
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StopRecordingProcessTest(unittest.TestCase):
    def test_graceful_stop(self):
        process = Mock()
        process.wait.return_value = 255
        with patch.object(module.os, 'name', 'posix'):
            self.assertTrue(module.stop_recording_process(process))
        process.send_signal.assert_called_once_with(signal.SIGINT)
        process.wait.assert_called_once_with(timeout=15)
        process.kill.assert_not_called()

    def test_timeout_forces_stop_and_reaps(self):
        process = Mock()
        process.wait.side_effect = [subprocess.TimeoutExpired('ffmpeg', 15), 0]
        with patch.object(module.os, 'name', 'posix'):
            self.assertFalse(module.stop_recording_process(process))
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_count, 2)
        process.wait.assert_any_call(timeout=15)
        process.wait.assert_any_call()

    def test_exited_windows_process_is_reaped(self):
        process = Mock()
        process.stdin.write.side_effect = BrokenPipeError()
        with patch.object(module.os, 'name', 'nt'):
            module.stop_recording_process(process)
        process.wait.assert_called_once_with(timeout=15)
        process.kill.assert_not_called()


if __name__ == '__main__':
    unittest.main()
