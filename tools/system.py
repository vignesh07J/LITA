import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = PROJECT_ROOT / "workspace"


def _format_bytes(value: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]

    size = float(value)

    for unit in units:
        if size < 1024:
            return f"{size:.1f} {unit}"

        size /= 1024

    return f"{size:.1f} PB"


def _get_memory_info() -> str:
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        memory = MEMORYSTATUSEX()
        memory.dwLength = ctypes.sizeof(MEMORYSTATUSEX)

        ctypes.windll.kernel32.GlobalMemoryStatusEx(
            ctypes.byref(memory)
        )

        total = memory.ullTotalPhys
        available = memory.ullAvailPhys
        used = total - available

        return (
            f"RAM: {_format_bytes(used)} used / "
            f"{_format_bytes(total)} total "
            f"({memory.dwMemoryLoad}% used)"
        )

    except Exception as error:
        return f"RAM information unavailable: {error}"


def _get_gpu_info() -> str:
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,"
                "utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )

        if result.returncode != 0:
            return "NVIDIA GPU information unavailable."

        lines = [
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip()
        ]

        if not lines:
            return "No NVIDIA GPU detected."

        output = []

        for index, line in enumerate(lines, start=1):
            parts = [
                part.strip()
                for part in line.split(",")
            ]

            if len(parts) != 5:
                continue

            name, total, used, utilization, temperature = parts

            output.append(
                f"GPU {index}: {name}\n"
                f"  VRAM: {used} MiB / {total} MiB\n"
                f"  Utilization: {utilization}%\n"
                f"  Temperature: {temperature} °C"
            )

        if not output:
            return "GPU information could not be parsed."

        return "\n".join(output)

    except FileNotFoundError:
        return "nvidia-smi was not found."

    except subprocess.TimeoutExpired:
        return "GPU information request timed out."

    except Exception as error:
        return f"GPU information unavailable: {error}"


def _get_disk_info() -> str:
    try:
        total, used, free = shutil.disk_usage(
            PROJECT_ROOT
        )

        return (
            f"Lita drive: {_format_bytes(used)} used / "
            f"{_format_bytes(total)} total / "
            f"{_format_bytes(free)} free"
        )

    except Exception as error:
        return f"Disk information unavailable: {error}"


def get_system_info() -> str:
    """
    Return read-only information about the computer
    running Lita.
    """

    cpu_count = os.cpu_count() or 1

    python_version = (
        f"{sys.version_info.major}."
        f"{sys.version_info.minor}."
        f"{sys.version_info.micro}"
    )

    return "\n".join(
        [
            "SYSTEM INFORMATION",
            "=" * 50,
            f"Operating System: {platform.platform()}",
            f"Windows Version: {platform.version()}",
            f"Machine: {platform.machine()}",
            f"CPU Threads: {cpu_count}",
            f"Python Version: {python_version}",
            "",
            _get_memory_info(),
            "",
            _get_gpu_info(),
            "",
            _get_disk_info(),
            "",
            f"Lita Project: {PROJECT_ROOT}",
            f"Lita Workspace: {WORKSPACE}",
        ]
    )