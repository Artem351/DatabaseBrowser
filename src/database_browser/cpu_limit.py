"""Apply Windows' CPU budget to the application process."""

import ctypes
import sys
from ctypes import wintypes

_CPU_RATE_CONTROL = 15
_ENABLE = 0x1
_HARD_CAP = 0x4


class _CpuRate(ctypes.Structure):
    _fields_ = [("flags", wintypes.DWORD), ("rate", wintypes.DWORD)]


def limit_cpu_usage(max_percent: int) -> None:
    if sys.platform != "win32":
        return

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = wintypes.LPVOID, wintypes.LPCWSTR
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.argtypes = ()
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    )
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = wintypes.HANDLE, wintypes.HANDLE
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        rate = _CpuRate(_ENABLE | _HARD_CAP, max_percent * 100)
        if not kernel.SetInformationJobObject(job, _CPU_RATE_CONTROL, ctypes.byref(rate), ctypes.sizeof(rate)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        #Windows keeps the job alive as long as its process is running
        kernel.CloseHandle(job)
