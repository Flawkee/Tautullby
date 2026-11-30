"""On-demand, read-only host process information."""

from functools import lru_cache
import os
from pathlib import Path
import sys
import time


_STATES = {'R': 'Running', 'S': 'Sleeping', 'D': 'I/O wait', 'Z': 'Zombie',
           'T': 'Stopped', 't': 'Tracing', 'I': 'Idle', 'X': 'Exited'}


def supported():
    return sys.platform == 'win32' or sys.platform.startswith('linux')


@lru_cache(maxsize=256)
def _linux_account(uid):
    import pwd

    try:
        return pwd.getpwuid(uid).pw_name
    except (KeyError, OSError):
        return str(uid)


def _linux_values(path, filename):
    try:
        return dict(line.split(':', 1) for line in (path / filename).read_text(errors='replace').splitlines()
                    if ':' in line)
    except OSError:
        return {}


def _linux_stat(path):
    before, _, after = (path / 'stat').read_text(errors='replace').rpartition(') ')
    fields = after.split()
    return before.partition('(')[2], fields


def _linux_processes():
    tick = os.sysconf('SC_CLK_TCK')
    page = os.sysconf('SC_PAGE_SIZE')
    boot_time = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
    with os.scandir('/proc') as entries:
        for entry in entries:
            if not entry.name.isascii() or not entry.name.isdecimal():
                continue
            path = Path(entry.path)
            try:
                name, stat = _linux_stat(path)
                status = _linux_values(path, 'status')
                uid = status.get('Uid', '').split()
                io = _linux_values(path, 'io')
                services = _linux_services(path)
                row = {
                    'pid': int(entry.name), 'parent_pid': int(stat[1]), 'name': name,
                    'identity': stat[19], 'started': boot_time + int(stat[19]) / tick,
                    'cpu_time': (int(stat[11]) + int(stat[12])) / tick,
                    'memory': max(0, int(stat[21])) * page, 'threads': int(stat[17]),
                    'read_bytes': int(io['read_bytes']) if 'read_bytes' in io else None,
                    'write_bytes': int(io['write_bytes']) if 'write_bytes' in io else None,
                    'user': _linux_account(int(uid[1])) if len(uid) > 1 else None,
                    'state': _STATES.get(stat[0], stat[0]), 'services': services,
                }
            except (OSError, IndexError, ValueError):
                # Processes can exit between enumeration and reading their counters.
                continue
            yield row


def _linux_services(path):
    try:
        groups = (path / 'cgroup').read_text(errors='replace').splitlines()
    except OSError:
        return []
    services = []
    for group in groups:
        parts = group.split(':', 2)
        if len(parts) == 3:
            name = next((part for part in reversed(parts[2].split('/'))
                         if part.endswith(('.service', '.scope'))), None)
            if name and name not in services:
                services.append(name)
    return services


def _readlink(path):
    try:
        return os.readlink(path)
    except OSError:
        return None


def snapshot():
    sampled_at = time.monotonic()
    if sys.platform == 'win32':
        from tautullby import process_windows
        rows = list(process_windows.processes())
    else:
        rows = list(_linux_processes())

    by_pid = {row['pid']: row for row in rows}
    for row in rows:
        parent = by_pid.get(row['parent_pid'])
        if parent and parent is not row and (not parent['started'] or not row['started']
                                             or parent['started'] <= row['started']):
            row['parent_name'] = parent['name']
            row['parent_identity'] = parent['identity']
    return {'sampled_at': sampled_at, 'cores': os.cpu_count() or 1, 'processes': rows,
            'io_scope': 'Process I/O includes file, device, and network transfers.' if sys.platform == 'win32'
            else 'Process I/O shows storage bytes attributed to each process.'}


def details(pid, identity):
    if sys.platform == 'win32':
        from tautullby import process_windows
        return process_windows.details(pid, identity)

    path = Path('/proc') / str(pid)
    try:
        if _linux_stat(path)[1][19] != identity:
            return None
        result = {'executable': _readlink(path / 'exe'), 'directory': _readlink(path / 'cwd')}
        return result if _linux_stat(path)[1][19] == identity else None
    except (OSError, IndexError):
        return None
