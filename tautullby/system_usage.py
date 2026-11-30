"""Lightweight host usage snapshots for the dashboard."""

import ctypes
import os
import shutil
import sys
import threading
import time

import tautullby
from tautullby import system_io


_lock = threading.Lock()
_sample_at = 0
_previous_cpu = None
_previous_io = {}
_latest = {}


def _linux_counters():
    with open('/proc/stat', encoding='ascii') as file:
        fields = [int(value) for value in file.readline().split()[1:9]]
    memory = {}
    with open('/proc/meminfo', encoding='ascii') as file:
        for line in file:
            name, value = line.split(':', 1)
            if name in ('MemTotal', 'MemAvailable'):
                memory[name] = int(value.split()[0]) * 1024
    return (sum(fields), sum(fields[3:5])), (memory['MemTotal'], memory['MemAvailable'])


def _windows_counters():
    class MemoryStatus(ctypes.Structure):
        _fields_ = [('length', ctypes.c_uint32), ('load', ctypes.c_uint32),
                    ('total', ctypes.c_uint64), ('available', ctypes.c_uint64),
                    ('total_page', ctypes.c_uint64), ('available_page', ctypes.c_uint64),
                    ('total_virtual', ctypes.c_uint64), ('available_virtual', ctypes.c_uint64),
                    ('available_extended', ctypes.c_uint64)]

    kernel = ctypes.windll.kernel32
    idle, system, user = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
    if not kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
        raise OSError('GetSystemTimes failed')
    memory = MemoryStatus()
    memory.length = ctypes.sizeof(memory)
    if not kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise OSError('GlobalMemoryStatusEx failed')
    return (system.value + user.value, idle.value), (memory.total, memory.available)


def _sysctl(library, name, output):
    size = ctypes.c_size_t(ctypes.sizeof(output))
    if library.sysctlbyname(name, ctypes.byref(output), ctypes.byref(size), None, 0):
        raise OSError(f'{name.decode("ascii")} is unavailable')
    return output


def _macos_counters():
    library = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
    total = _sysctl(library, b'hw.memsize', ctypes.c_uint64()).value
    task = ctypes.c_uint32.in_dll(library, 'mach_task_self_')
    host = library.mach_host_self()
    ticks = (ctypes.c_uint32 * 4)()
    pages = (ctypes.c_uint32 * 64)()
    try:
        # HOST_CPU_LOAD_INFO and HOST_VM_INFO64.
        if library.host_statistics(host, 3, ticks, ctypes.byref(ctypes.c_uint32(len(ticks)))):
            raise OSError('host CPU statistics are unavailable')
        if library.host_statistics64(host, 4, pages, ctypes.byref(ctypes.c_uint32(len(pages)))):
            raise OSError('host memory statistics are unavailable')
    finally:
        library.mach_port_deallocate(task, host)
    available = (pages[0] + pages[2]) * os.sysconf('SC_PAGE_SIZE')
    return (sum(ticks), ticks[2]), (total, available)


def _freebsd_counters():
    library = ctypes.CDLL(None)
    ticks = _sysctl(library, b'kern.cp_time', (ctypes.c_long * 5)())
    total = _sysctl(library, b'hw.physmem', ctypes.c_ulong()).value
    free = _sysctl(library, b'vm.stats.vm.v_free_count', ctypes.c_uint()).value
    inactive = _sysctl(library, b'vm.stats.vm.v_inactive_count', ctypes.c_uint()).value
    return (sum(ticks), ticks[4]), (total, (free + inactive) * os.sysconf('SC_PAGE_SIZE'))


def _usage(total, available):
    used = max(0, min(total, total - available))
    return {'percent': round(100 * used / total, 1), 'used': used, 'total': total}


def _io_rates(name, read_counters, fields, elapsed):
    try:
        current = read_counters()
    except (AttributeError, OSError, ValueError):
        current = {}
    previous = _previous_io.get(name, {})
    _previous_io[name] = current
    if elapsed <= 0:
        return None

    deltas = []
    for device in current.keys() & previous.keys():
        change = tuple(new - old for new, old in zip(current[device], previous[device]))
        if all(value >= 0 for value in change):
            deltas.append(change)
    if not deltas:
        return None
    return {field: sum(values) / elapsed for field, values in zip(fields, zip(*deltas))}


def snapshot():
    global _sample_at, _previous_cpu, _latest
    with _lock:
        now = time.monotonic()
        elapsed = now - _sample_at
        warming_up = _latest and (
            (_previous_cpu and _latest['cpu'] is None)
            or any(counters and _latest[name] is None for name, counters in _previous_io.items())
        )
        if _latest and elapsed < (1 if warming_up else 10):
            return _latest

        cpu_percent = memory = disk = None
        providers = {'win32': _windows_counters, 'linux': _linux_counters,
                     'darwin': _macos_counters, 'freebsd': _freebsd_counters}
        counters = next((provider for platform, provider in providers.items() if sys.platform.startswith(platform)), None)
        if counters:
            try:
                cpu, ram = counters()
                memory = _usage(*ram)
                if _previous_cpu:
                    total = cpu[0] - _previous_cpu[0]
                    idle = cpu[1] - _previous_cpu[1]
                    if total > 0:
                        cpu_percent = round(100 * max(0, min(total, total - idle)) / total, 1)
                _previous_cpu = cpu
            except (AttributeError, OSError, ValueError, KeyError, ZeroDivisionError):
                pass
        try:
            storage = shutil.disk_usage(tautullby.DATA_DIR)
            disk = _usage(storage.total, storage.total - storage.used)
        except (OSError, ZeroDivisionError):
            pass

        disk_io = _io_rates('disk_io', system_io.disk_counters, ('read', 'write'), elapsed)
        network = _io_rates('network', system_io.network_counters, ('receive', 'send', 'drops'), elapsed)
        _sample_at = now
        _latest = {'cpu': cpu_percent, 'memory': memory, 'disk': disk, 'disk_io': disk_io, 'network': network}
        return _latest
