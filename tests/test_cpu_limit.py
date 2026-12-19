"""Check the hard CPU limit in a separate Windows process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Objects require Windows")
def test_windows_reports_a_hard_cpu_limit_for_the_process():
    script = """
import ctypes
from ctypes import wintypes
from database_browser.cpu_limit import limit_cpu_usage

limit_cpu_usage(30)
query = ctypes.WinDLL('kernel32', use_last_error=True).QueryInformationJobObject
query.argtypes = wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID
query.restype = wintypes.BOOL
info = (wintypes.DWORD * 2)()
if not query(None, 15, ctypes.byref(info), ctypes.sizeof(info), None):
    raise ctypes.WinError(ctypes.get_last_error())
assert list(info) == [5, 3000], list(info)
"""
    src = Path(__file__).resolve().parents[1] / "src"
    result = subprocess.run(
        [sys.executable, "-c", script], env={**os.environ, "PYTHONPATH": str(src)},
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stderr
