"""Laptop specs and live resource use (CPU, RAM, GPU) for the app's dashboard."""

from __future__ import annotations

import os
import platform
from dataclasses import dataclass, field

import psutil

GB = 1024 ** 3


def _cpu_name() -> str:
    if platform.system() == "Windows":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    return platform.processor() or "unknown CPU"


class _Gpu:
    def __init__(self):
        self.handle = None
        try:
            import pynvml
            pynvml.nvmlInit()
            self.nv = pynvml
            self.handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:
            self.nv = None

    def specs(self) -> dict:
        if not self.handle:
            return {}
        nv = self.nv
        name = nv.nvmlDeviceGetName(self.handle)
        name = name.decode() if isinstance(name, bytes) else name
        driver = nv.nvmlSystemGetDriverVersion()
        driver = driver.decode() if isinstance(driver, bytes) else driver
        return {"name": name, "vram_gb": nv.nvmlDeviceGetMemoryInfo(self.handle).total / GB,
                "driver": driver}

    def sample(self) -> dict:
        if not self.handle:
            return {}
        # On laptops the NVIDIA GPU sleeps when idle (hybrid graphics), and NVML then answers
        # some queries with "Unknown Error". Treat each reading as optional.
        nv = self.nv

        def safe(fn, *a):
            try:
                return fn(self.handle, *a)
            except Exception:
                return None

        mem = safe(nv.nvmlDeviceGetMemoryInfo)
        util = safe(nv.nvmlDeviceGetUtilizationRates)
        temp = safe(nv.nvmlDeviceGetTemperature, nv.NVML_TEMPERATURE_GPU)
        if mem is None:
            return {}
        return {"util": util.gpu if util is not None else 0,
                "vram_used_gb": mem.used / GB, "vram_total_gb": mem.total / GB, "temp_c": temp}


@dataclass
class Sample:
    cpu: float
    ram_used_gb: float
    ram_total_gb: float
    alfred_ram_gb: float
    ollama_ram_gb: float
    gpu: dict = field(default_factory=dict)
    battery: float | None = None
    plugged: bool | None = None


class SysMon:
    def __init__(self):
        self.gpu = _Gpu()
        self.proc = psutil.Process(os.getpid())
        psutil.cpu_percent(None)

    def specs(self) -> dict:
        vm = psutil.virtual_memory()
        return {
            "os": f"{platform.system()} {platform.release()} ({platform.version()})",
            "cpu": _cpu_name(),
            "cores": f"{psutil.cpu_count(logical=False)} cores / {psutil.cpu_count()} threads",
            "ram_gb": vm.total / GB,
            "gpu": self.gpu.specs(),
            "disk_free_gb": psutil.disk_usage(os.path.abspath(os.sep)).free / GB,
        }

    def _tree_rss(self, p: psutil.Process) -> int:
        total = 0
        try:
            total = p.memory_info().rss
            for c in p.children(recursive=True):
                try:
                    total += c.memory_info().rss
                except psutil.Error:
                    pass
        except psutil.Error:
            pass
        return total

    def sample(self) -> Sample:
        vm = psutil.virtual_memory()
        ollama = 0
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower().startswith(("ollama", "llama-server")):
                try:
                    ollama += p.memory_info().rss
                except psutil.Error:
                    pass
        bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        return Sample(cpu=psutil.cpu_percent(None), ram_used_gb=(vm.total - vm.available) / GB,
                      ram_total_gb=vm.total / GB, alfred_ram_gb=self._tree_rss(self.proc) / GB,
                      ollama_ram_gb=ollama / GB, gpu=self.gpu.sample(),
                      battery=bat.percent if bat else None,
                      plugged=bat.power_plugged if bat else None)
