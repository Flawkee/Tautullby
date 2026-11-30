from io import StringIO

import pytest

import tautullby
from tautullby import system_io, system_usage


@pytest.mark.parametrize('platform, provider', [
    ('win32', '_windows_counters'), ('linux', '_linux_counters'),
    ('darwin', '_macos_counters'), ('freebsd14', '_freebsd_counters'),
])
def test_system_usage_uses_the_same_metrics_and_caches_across_platforms(monkeypatch, tmp_path, platform, provider):
    measurements = iter([((100, 70), (100, 75)), ((200, 100), (100, 75))])
    now = 100
    monkeypatch.setattr(tautullby, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(system_usage.sys, 'platform', platform)
    monkeypatch.setattr(system_usage.time, 'monotonic', lambda: now)
    monkeypatch.setattr(system_usage, '_latest', {})
    monkeypatch.setattr(system_usage, '_previous_cpu', None)
    monkeypatch.setattr(system_usage, '_previous_io', {})
    monkeypatch.setattr(system_usage, '_sample_at', 0)
    monkeypatch.setattr(system_usage, provider, lambda: next(measurements))
    disk = iter([{'disk1': (100, 200)}, {'disk1': (500, 400)}])
    network = iter([{'nic1': (100, 200, 7)}, {'nic1': (900, 600, 8)}])
    monkeypatch.setattr(system_io, 'disk_counters', lambda: next(disk))
    monkeypatch.setattr(system_io, 'network_counters', lambda: next(network))

    first = system_usage.snapshot()
    assert first['cpu'] is None
    assert first['memory'] == {'percent': 25.0, 'used': 25, 'total': 100}
    assert 0 <= first['disk']['percent'] <= 100
    assert first['disk_io'] is None and first['network'] is None
    now += 2
    second = system_usage.snapshot()
    assert second['cpu'] == 70.0
    assert second['disk_io'] == {'read': 200.0, 'write': 100.0}
    assert second['network'] == {'receive': 400.0, 'send': 200.0, 'drops': 0.5}
    assert system_usage.snapshot() is second


def test_linux_cpu_and_memory_use_native_counters(monkeypatch):
    files = {'/proc/stat': 'cpu  10 0 20 70 4 5 6 7 10 11\n',
             '/proc/meminfo': 'MemTotal: 8000 kB\nMemAvailable: 3000 kB\n'}
    monkeypatch.setattr(system_usage, 'open', lambda path, **kwargs: StringIO(files[path]), raising=False)
    assert system_usage._linux_counters() == ((122, 74), (8192000, 3072000))


def test_io_rates_ignore_new_removed_and_reset_counters(monkeypatch):
    monkeypatch.setattr(system_usage, '_previous_io', {
        'network': {'steady': (100, 100, 0), 'reset': (10000, 10000, 3), 'removed': (1, 2, 0)},
    })
    counters = lambda: {'steady': (150, 200, 2), 'reset': (1, 2, 0), 'new': (999, 999, 0)}
    assert system_usage._io_rates('network', counters, ('receive', 'send', 'drops'), 10) == {
        'receive': 5.0, 'send': 10.0, 'drops': 0.2,
    }


def test_linux_disk_and_network_counters_exclude_partitions_and_virtual_duplicates(monkeypatch):
    files = {'/proc/diskstats': (
        '8 0 sda 2 0 4 0 3 0 8 0 0 0 0\n'
        '8 1 sda1 2 0 4 0 3 0 8 0 0 0 0\n'
        '253 0 dm-0 2 0 4 0 3 0 8 0 0 0 0\n'
    ), '/proc/net/dev': (
        'Inter-| Receive | Transmit\n'
        ' face | bytes packets errs drop | bytes packets errs drop\n'
        ' lo: 10 1 0 0 0 0 0 0 12 1 0 0 0 0 0 0\n'
        ' eth0: 100 5 0 3 0 0 0 0 300 10 0 4 0 0 0 0\n'
        ' br0: 100 5 0 3 0 0 0 0 300 10 0 4 0 0 0 0\n'
    )}
    hardware = {'/sys/block/sda/device', '/sys/class/net/eth0/device'}
    monkeypatch.setattr(system_io, 'open', lambda path, **kwargs: StringIO(files[path]), raising=False)
    monkeypatch.setattr(system_io.os.path, 'exists', hardware.__contains__)
    assert system_io._linux_disks() == {'sda': (2048, 4096)}
    assert system_io._linux_network() == {'eth0': (100, 300, 7)}
    hardware.clear()
    assert system_io._linux_network() == {'eth0': (100, 300, 7), 'br0': (100, 300, 7)}
