"""Utilities for stopping recording processes."""
import logging
import os
import signal
import subprocess


def stop_recording_process(process: subprocess.Popen, timeout: float = 15) -> None:
    """Ask FFmpeg to finish, then force it to stop if it does not exit in time."""
    try:
        if os.name == 'nt':
            if process.stdin:
                process.stdin.write(b'q')
                process.stdin.close()
        else:
            process.send_signal(signal.SIGINT)
    except (BrokenPipeError, ProcessLookupError):
        # The process may have exited between the caller's poll and the stop request.
        pass

    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        logging.warning('FFmpeg 未能在 %s 秒内退出，将强制终止', timeout)
        try:
            process.kill()
        except ProcessLookupError:
            pass
        process.wait()
