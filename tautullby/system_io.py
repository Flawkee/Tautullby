"""Cumulative host disk and network counters from the operating system."""

import ctypes
from functools import lru_cache
import os
import sys


def _linux_disks():
    counters = {}
    with open('/proc/diskstats', encoding='ascii') as file:
        for line in file:
            fields = line.split()
            if len(fields) >= 10 and os.path.exists(f'/sys/block/{fields[2]}/device'):
                # The kernel reports these sectors in 512-byte units.
                counters[fields[2]] = (int(fields[5]) * 512, int(fields[9]) * 512)
    return counters


def _linux_network():
    adapters = {}
    hardware = {}
    with open('/proc/net/dev', encoding='ascii') as file:
        next(file, None)
        next(file, None)
        for line in file:
            name, counters = line.rsplit(':', 1)
            name = name.strip()
            fields = counters.split()
            if name != 'lo' and len(fields) >= 16:
                values = (int(fields[0]), int(fields[8]), int(fields[3]) + int(fields[11]))
                adapters[name] = values
                if os.path.exists(f'/sys/class/net/{name}/device'):
                    hardware[name] = values
    return hardware or adapters


class _PdhRawCounter(ctypes.Structure):
    _fields_ = [
        ('status', ctypes.c_uint32),
        ('timestamp', ctypes.c_uint32 * 2),
        ('value', ctypes.c_int64),
        ('second_value', ctypes.c_int64),
        ('multi_count', ctypes.c_uint32),
    ]


@lru_cache(maxsize=1)
def _windows_disk_query():
    pdh = ctypes.windll.pdh
    query = ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)):
        raise OSError('Cannot open the Windows disk counters')
    handles = []
    try:
        for name in (r'\PhysicalDisk(_Total)\Disk Read Bytes/sec', r'\PhysicalDisk(_Total)\Disk Write Bytes/sec'):
            counter = ctypes.c_void_p()
            if pdh.PdhAddEnglishCounterW(query, ctypes.c_wchar_p(name), 0, ctypes.byref(counter)):
                raise OSError('Cannot open the Windows disk counter')
            handles.append(counter)
    except OSError:
        pdh.PdhCloseQuery(query)
        raise
    return pdh, query, handles


def _windows_disks():
    pdh, query, handles = _windows_disk_query()
    if pdh.PdhCollectQueryData(query):
        raise OSError('Cannot sample the Windows disk counters')
    values = []
    for handle in handles:
        counter = _PdhRawCounter()
        if pdh.PdhGetRawCounterValue(handle, None, ctypes.byref(counter)) or counter.status not in (0, 1):
            return {}
        values.append(counter.value)
    return {'physical': tuple(values)}


class _WindowsInterface(ctypes.Structure):
    """MIB_IF_ROW2, including the fields needed to find each aligned counter."""

    _fields_ = [
        ('luid', ctypes.c_uint64),
        ('index', ctypes.c_uint32),
        ('interface_guid', ctypes.c_uint32 * 4),
        ('alias', ctypes.c_uint16 * 257),
        ('description', ctypes.c_uint16 * 257),
        ('address_length', ctypes.c_uint32),
        ('address', ctypes.c_uint8 * 32),
        ('permanent_address', ctypes.c_uint8 * 32),
        ('mtu', ctypes.c_uint32),
        ('type', ctypes.c_uint32),
        ('tunnel_type', ctypes.c_uint32),
        ('media_type', ctypes.c_uint32),
        ('physical_media_type', ctypes.c_uint32),
        ('access_type', ctypes.c_uint32),
        ('direction_type', ctypes.c_uint32),
        ('flags', ctypes.c_uint8),
        ('oper_status', ctypes.c_uint32),
        ('admin_status', ctypes.c_uint32),
        ('media_status', ctypes.c_uint32),
        ('network_guid', ctypes.c_uint32 * 4),
        ('connection_type', ctypes.c_uint32),
    ] + [(name, ctypes.c_uint64) for name in (
        'tx_speed', 'rx_speed', 'rx_bytes', 'rx_unicast', 'rx_nonunicast', 'rx_drops',
        'rx_errors', 'rx_unknown', 'rx_unicast_bytes', 'rx_multicast_bytes', 'rx_broadcast_bytes',
        'tx_bytes', 'tx_unicast', 'tx_nonunicast', 'tx_drops', 'tx_errors',
        'tx_unicast_bytes', 'tx_multicast_bytes', 'tx_broadcast_bytes', 'tx_queue_length',
    )]


class _WindowsInterfaceTable(ctypes.Structure):
    _fields_ = [('length', ctypes.c_uint32), ('first', _WindowsInterface)]


def _windows_network():
    iphelper = ctypes.windll.iphlpapi
    table = ctypes.POINTER(_WindowsInterfaceTable)()
    if iphelper.GetIfTable2(ctypes.byref(table)):
        raise OSError('Cannot read the Windows network adapters')
    adapters = {}
    hardware = {}
    try:
        header = table.contents
        rows = (_WindowsInterface * header.length).from_address(ctypes.addressof(header.first))
        for row in rows:
            # Skip software loopbacks, filter drivers, and links that are down.
            if row.type != 24 and not (row.flags & 2) and row.oper_status == 1:
                values = (row.rx_bytes, row.tx_bytes, row.rx_drops + row.tx_drops)
                adapters[row.luid] = values
                if row.flags & 1:
                    hardware[row.luid] = values
        return hardware or adapters
    finally:
        iphelper.FreeMibTable(table)


def disk_counters():
    if sys.platform == 'win32':
        return _windows_disks()
    if sys.platform.startswith('linux'):
        return _linux_disks()
    return {}


def network_counters():
    if sys.platform == 'win32':
        return _windows_network()
    if sys.platform.startswith('linux'):
        return _linux_network()
    return {}
