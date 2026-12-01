"""Combine independently stored Emby activity and history for app administrators."""

from concurrent.futures import ThreadPoolExecutor, wait
from collections import defaultdict
import json
import sqlite3

import cherrypy

from tautullby import database, emby_analytics, helpers, instances, logger, pmsconnect


_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix='emby-dashboard')


def over_instances(func):
    request = cherrypy.request
    selection = getattr(request, 'emby_selection', None)
    for item in instances.registry.enabled():
        with instances.scope(item):
            request.emby_selection = item.id
            try:
                data = func()
            except sqlite3.Error:
                logger.exception('Could not read stored data for Emby instance %s.', item.id)
            else:
                yield item, data
            finally:
                request.emby_selection = selection


def annotate(item, rows):
    return [dict(row, instance_id=item.id, instance_name=item.name) for row in rows]


def _remote_snapshot(item, kind, fetch):
    with item.lock:
        snapshot = item.runtime.setdefault('dashboard_snapshots', {}).setdefault(kind, {})
        pending = snapshot.get('pending')
        if pending is None or pending.done():
            with instances.scope(item):
                snapshot['pending'] = _POOL.submit(instances.bind(fetch))
        return snapshot


def remote_snapshots(kind, fetch):
    sources = [(item, _remote_snapshot(item, kind, fetch)) for item in instances.registry.enabled()]
    wait([snapshot['pending'] for _, snapshot in sources], timeout=2)
    for item, snapshot in sources:
        pending = snapshot['pending']
        if pending.done():
            try:
                snapshot['value'] = pending.result()
            except Exception:
                logger.exception('Could not get dashboard data for Emby instance %s.', item.id)
        yield item, snapshot.get('value')


def activity():
    sessions = []
    for item, result in remote_snapshots('activity', lambda: pmsconnect.PmsConnect().get_current_activity()):
        if item.public_info()['online'] is False:
            continue
        sessions.extend(annotate(item, (result or {}).get('sessions', [])))
    result = {'sessions': sessions, 'stream_count': str(len(sessions)), 'stream_count_direct_play': 0,
              'stream_count_direct_stream': 0, 'stream_count_transcode': 0,
              'total_bandwidth': 0, 'lan_bandwidth': 0, 'wan_bandwidth': 0}
    for row in sessions:
        decision = {'transcode': 'transcode', 'copy': 'direct_stream'}.get(row.get('transcode_decision'), 'direct_play')
        result['stream_count_' + decision] += 1
        bandwidth = helpers.cast_to_int(row.get('bandwidth'))
        result['total_bandwidth'] += bandwidth
        result['lan_bandwidth' if row.get('location') == 'lan' else 'wan_bandwidth'] += bandwidth
    return result


def recently_added(count=10, media_type=''):
    def fetch():
        return pmsconnect.PmsConnect().get_recently_added_details(count=count, media_type=media_type)

    rows = []
    for item, result in remote_snapshots(('recently_added', count, media_type), fetch):
        rows.extend(annotate(item, (result or {}).get('recently_added', [])))
    return sorted(rows, key=lambda row: (helpers.cast_to_int(row.get('added_at')), row['instance_id']),
                  reverse=True)[:count]


def history_page(fetch, kwargs):
    args = kwargs.copy()
    if args.get('json_data'):
        try:
            request = json.loads(args['json_data'])
            column = request['columns'][int(request['order'][0]['column'])]['data']
            direction = request['order'][0]['dir']
        except (ValueError, TypeError, KeyError, IndexError):
            raise cherrypy.HTTPError(400, 'Invalid history table request.')
    else:
        column, direction = args.get('order_column', 'date'), args.get('order_dir', 'desc')
        request = {name: args.get(name, default) for name, default in
                   (('start', 0), ('length', 25), ('draw', 0))}
    start = max(0, helpers.cast_to_int(request.get('start', 0)))
    requested_length = helpers.cast_to_int(request.get('length', 25))
    length = min(1000, max(1, requested_length))
    if args.get('json_data'):
        args['json_data'] = json.dumps(dict(request, start=0, length=start + length))
    else:
        args.update(start=0, length=start + length)

    response = {'draw': request.get('draw', 0), 'recordsTotal': 0, 'recordsFiltered': 0, 'data': []}
    for item, result in over_instances(lambda: fetch(args)):
        if result:
            for count in ('recordsTotal', 'recordsFiltered'):
                response[count] += result[count]
            response['data'].extend(annotate(item, result['data']))
    column = {'duration': 'play_duration'}.get(column, column)

    def sort_key(row):
        value = row.get(column)
        normalized = value.lower() if isinstance(value, str) else value
        return (str(type(normalized)), normalized, row['instance_id'], row.get('row_id') or 0)

    response['data'].sort(key=sort_key, reverse=direction == 'desc')
    response['data'] = response['data'][start:start + length]
    return response


def recorded_rows(start, end, **filters):
    return [row for _, rows in over_instances(lambda: emby_analytics.history_rows(start, end, **filters)) for row in rows]


def chart(fetch):
    categories = {}
    totals = defaultdict(lambda: defaultdict(int))
    for _, data in over_instances(fetch):
        if not data:
            continue
        categories.update(dict.fromkeys(data['categories']))
        for series in data['series']:
            for label, value in zip(data['categories'], series['data']):
                totals[series['name']][label] += value or 0
    return {'categories': list(categories), 'series': [
        {'name': name, 'data': [values[category] for category in categories]} for name, values in totals.items()
    ]}


def graph_options():
    db = database.MonitorDatabase()
    return {
        'libraries': db.select('SELECT section_id AS id, section_name AS name FROM library_sections '
                               'WHERE COALESCE(is_archived, 0) = 0 ORDER BY section_name'),
        'viewers': db.select('SELECT user_id AS id, COALESCE(NULLIF(friendly_name, ""), username) AS name '
                             'FROM users WHERE user_id > 0 AND is_archived = 0 AND deleted_user = 0 ORDER BY name'),
        'devices': [row['player'] for row in db.select('SELECT DISTINCT player FROM session_history '
                                                       'WHERE player IS NOT NULL AND player != "" ORDER BY player')],
    }
