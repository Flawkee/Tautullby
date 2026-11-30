"""Windows process, account, and service information from read-only APIs."""

from collections import defaultdict
import ctypes as c
from ctypes import wintypes as w
from functools import lru_cache


_QUERY_LIMITED_INFORMATION = 0x1000
_EPOCH = 116444736000000000


class _ProcessEntry(c.Structure):
    _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', c.c_size_t),
                ('module', w.DWORD), ('threads', w.DWORD), ('parent_pid', w.DWORD),
                ('priority', w.LONG), ('flags', w.DWORD), ('name', w.WCHAR * 260)]


class _MemoryCounters(c.Structure):
    _fields_ = [('size', w.DWORD), ('faults', w.DWORD)] + [(name, c.c_size_t) for name in (
        'peak_working_set', 'working_set', 'peak_paged_pool', 'paged_pool',
        'peak_nonpaged_pool', 'nonpaged_pool', 'pagefile', 'peak_pagefile',
    )]


class _IoCounters(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in ('reads', 'writes', 'other', 'read_bytes', 'write_bytes', 'other_bytes')]


class _ServiceStatus(c.Structure):
    _fields_ = [(name, w.DWORD) for name in ('type', 'state', 'controls', 'exit_code', 'service_exit_code',
                                             'checkpoint', 'wait_hint', 'pid', 'flags')]


class _ServiceEntry(c.Structure):
    _fields_ = [('name', w.LPWSTR), ('display_name', w.LPWSTR), ('status', _ServiceStatus)]


@lru_cache(maxsize=1)
def _libraries():
    kernel = c.WinDLL('kernel32', use_last_error=True)
    advapi = c.WinDLL('advapi32', use_last_error=True)
    for function in (kernel.CreateToolhelp32Snapshot, kernel.OpenProcess, advapi.OpenSCManagerW):
        function.restype = w.HANDLE
    return kernel, advapi


@lru_cache(maxsize=256)
def _account_name(sid):
    _, advapi = _libraries()
    name = c.create_unicode_buffer(256)
    domain = c.create_unicode_buffer(256)
    name_length, domain_length, kind = w.DWORD(len(name)), w.DWORD(len(domain)), w.DWORD()
    if advapi.LookupAccountSidW(None, c.create_string_buffer(sid), name, c.byref(name_length),
                               domain, c.byref(domain_length), c.byref(kind)):
        return f'{domain.value}\\{name.value}' if domain.value else name.value
    return None


def _owner(handle):
    kernel, advapi = _libraries()
    token = w.HANDLE()
    if not advapi.OpenProcessToken(handle, 0x0008, c.byref(token)):  # TOKEN_QUERY
        return None
    try:
        size = w.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, c.byref(size))  # TokenUser
        if not size.value:
            return None
        data = c.create_string_buffer(size.value)
        if advapi.GetTokenInformation(token, 1, data, size, c.byref(size)):
            sid = c.cast(data, c.POINTER(c.c_void_p)).contents
            return _account_name(c.string_at(sid, advapi.GetLengthSid(sid)))
        return None
    finally:
        kernel.CloseHandle(token)


def _services():
    _, advapi = _libraries()
    manager = advapi.OpenSCManagerW(None, None, 0x0004)  # SC_MANAGER_ENUMERATE_SERVICE
    services = defaultdict(list)
    if not manager:
        return services
    try:
        resume = w.DWORD()
        buffer = c.create_string_buffer(256 * 1024)
        while True:
            needed, returned = w.DWORD(), w.DWORD()
            complete = advapi.EnumServicesStatusExW(c.c_void_p(manager), 0, 0x30, 1, buffer, len(buffer),
                                                    c.byref(needed), c.byref(returned), c.byref(resume), None)
            if not complete and (c.get_last_error() != 234 or not returned.value):  # ERROR_MORE_DATA
                break
            rows = c.cast(buffer, c.POINTER(_ServiceEntry))
            for index in range(returned.value):
                entry = rows[index]
                if entry.status.pid and entry.name:
                    services[entry.status.pid].append(entry.name)
            if complete:
                break
        return services
    finally:
        advapi.CloseServiceHandle(c.c_void_p(manager))


def _times(handle):
    kernel, _ = _libraries()
    started, ended, system, user = c.c_uint64(), c.c_uint64(), c.c_uint64(), c.c_uint64()
    if kernel.GetProcessTimes(handle, c.byref(started), c.byref(ended), c.byref(system), c.byref(user)):
        return started.value, (system.value + user.value) / 10_000_000
    return None, None


def _counters(pid):
    kernel, _ = _libraries()
    process = kernel.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
    row = dict.fromkeys(('identity', 'started', 'cpu_time', 'memory', 'read_bytes', 'write_bytes', 'user'))
    if not process:
        return row
    handle = c.c_void_p(process)
    try:
        started, cpu_time = _times(handle)
        if started:
            row.update(identity=str(started), started=(started - _EPOCH) / 10_000_000, cpu_time=cpu_time)
        memory = _MemoryCounters()
        memory.size = c.sizeof(memory)
        if kernel.K32GetProcessMemoryInfo(handle, c.byref(memory), memory.size):
            row['memory'] = memory.working_set
        io = _IoCounters()
        if kernel.GetProcessIoCounters(handle, c.byref(io)):
            row.update(read_bytes=io.read_bytes, write_bytes=io.write_bytes)
        row['user'] = _owner(handle)
        return row
    finally:
        kernel.CloseHandle(handle)


def processes():
    kernel, _ = _libraries()
    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, c.c_void_p(-1).value):
        raise OSError('Windows could not enumerate processes')
    handle = c.c_void_p(snapshot)
    try:
        services = _services()
        entry = _ProcessEntry()
        entry.size = c.sizeof(entry)
        more = kernel.Process32FirstW(handle, c.byref(entry))
        while more:
            yield dict(_counters(entry.pid), pid=entry.pid, parent_pid=entry.parent_pid,
                       threads=entry.threads, name=entry.name, state=None, services=services[entry.pid])
            more = kernel.Process32NextW(handle, c.byref(entry))
    finally:
        kernel.CloseHandle(handle)


def details(pid, identity):
    kernel, _ = _libraries()
    process = kernel.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return None
    handle = c.c_void_p(process)
    try:
        if str(_times(handle)[0]) != identity:
            return None
        path = c.create_unicode_buffer(32768)
        size = w.DWORD(len(path))
        executable = path.value if kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(size)) else None
        return {'executable': executable}
    finally:
        kernel.CloseHandle(handle)
