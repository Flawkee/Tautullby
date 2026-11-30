from tautullby import process_monitor


def test_linux_parser_preserves_process_name_and_finds_service(tmp_path):
    (tmp_path / 'stat').write_text('123 (worker ) helper) S 111 1 2\n')
    (tmp_path / 'cgroup').write_text('0::/system.slice/emby-server.service\n'
                                    '2:cpu:/system.slice/emby-server.service\n')
    assert process_monitor._linux_stat(tmp_path) == ('worker ) helper', ['S', '111', '1', '2'])
    assert process_monitor._linux_services(tmp_path) == ['emby-server.service']


def test_snapshot_does_not_treat_reused_pid_as_parent(monkeypatch):
    rows = [
        {'pid': 1, 'parent_pid': 0, 'started': 15, 'name': 'new process', 'identity': '15'},
        {'pid': 2, 'parent_pid': 1, 'started': 10, 'name': 'older child', 'identity': '10'},
        {'pid': 3, 'parent_pid': 1, 'started': 20, 'name': 'younger child', 'identity': '20'},
    ]
    monkeypatch.setattr(process_monitor.sys, 'platform', 'linux')
    monkeypatch.setattr(process_monitor, '_linux_processes', lambda: iter(rows))
    snapshot = process_monitor.snapshot()
    assert 'parent_name' not in snapshot['processes'][1]
    assert snapshot['processes'][2]['parent_name'] == 'new process'
    assert snapshot['processes'][2]['parent_identity'] == '15'
