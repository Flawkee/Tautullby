"""Combine independently stored Emby activity and history for app administrators."""

from concurrent.futures import ThreadPoolExecutor, wait
from collections import defaultdict
import json
import sqlite3
import sys

import cherrypy

import tautullby
from tautullby import database, datafactory, emby_analytics, helpers, instances, logger, pmsconnect


_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix='emby-dashboard')
_SEARCH_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix='emby-search')


def over_instances(func, filters=None):
    request = cherrypy.request
    selection = getattr(request, 'emby_selection', None)
    combining = getattr(request, 'emby_combining', False)
    for item in instances.registry.enabled():
        if filters is not None and item.id not in filters:
            continue
        with instances.scope(item):
            request.emby_selection = item.id
            request.emby_combining = True
            try:
                data = func(filters[item.id]) if filters is not None else func()
            except sqlite3.Error:
                logger.exception('Could not read stored data for Emby instance %s.', item.id)
            else:
                yield item, data
            finally:
                request.emby_selection = selection
                request.emby_combining = combining


def annotate(item, rows):
    return [dict(row, instance_id=item.id, instance_name=item.name) for row in rows]


def dashboard_session(item, row):
    return dict(row, instance_id=item.id, instance_name=item.name,
                dashboard_key=f"{item.id}-{row['session_key']}")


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
        sessions.extend(dashboard_session(item, row) for row in (result or {}).get('sessions', []))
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


def search_results(query, limit):
    query = query.strip()
    if not query:
        return {'results_count': 0, 'results_list': {}}

    limit = min(100, max(1, helpers.cast_to_int(limit) or 30))
    registry = instances.registry
    members = sorted(registry.enabled(), key=lambda item: item is not registry.default)

    def fetch():
        return pmsconnect.PmsConnect().get_search_results(query=query, limit=limit)

    futures = {}
    for item in members:
        with instances.scope(item):
            futures[item] = _SEARCH_POOL.submit(instances.bind(fetch))
    timeout = 2 * max((item.config.PMS_TIMEOUT for item in members), default=15)
    done, _ = wait(futures.values(), timeout=max(10, timeout))
    results = []
    unavailable = []
    for item, future in futures.items():
        result = None
        if future in done:
            try:
                result = future.result()
            except Exception:
                logger.exception('Could not search Emby instance %s.', item.id)
        else:
            future.cancel()
        if result:
            results.append((item, result['results_list']))
        else:
            unavailable.append(item.name)

    combined = combine_search_results(results)
    return {'results_count': sum(map(len, combined.values())), 'results_list': combined,
            'unavailable_instances': unavailable}


def combine_search_results(results):
    providers = {'imdb', 'tmdb', 'tvdb', 'musicbrainzartist', 'musicbrainzalbum', 'musicbrainztrack'}
    copies = {}
    for item, media in results:
        for kind, rows in media.items():
            for row in rows:
                key = (item.id, kind, str(row['rating_key']))
                copies.setdefault(key, dict(row, instance_id=item.id, instance_name=item.name))

    provider_ids = {}
    for key, row in copies.items():
        identifiers = (guid.casefold().split('://', 1) for guid in (row.get('guids') or ()))
        provider_ids[key] = {(parts[0], parts[1]) for parts in identifiers
                             if len(parts) == 2 and parts[0] in providers and parts[1]}

    positions = {key: index for index, key in enumerate(copies)}
    families = []
    for family in emby_analytics.matching_media_items(provider_ids):
        if len({key[0] for key in family}) == len(family):
            families.append(sorted(family, key=positions.get))
        else:
            families.extend([key] for key in family)

    output = defaultdict(list)
    for family in sorted(families, key=lambda family: positions[family[0]]):
        members = [copies[key] for key in family]
        representative = next((row for row in members if row.get('thumb')), members[0])
        sources = [{field: row[field] for field in ('instance_id', 'instance_name', 'rating_key')} for row in members]
        output[family[0][1]].append(dict(representative, sources=sources))
    return dict(output)


def qualified_ids(values):
    if not values:
        return None
    selected = defaultdict(list)
    enabled = {item.id for item in instances.registry.enabled()}
    for value in helpers.split_strip(values):
        instance_id, _, local_id = value.partition(':')
        if instance_id not in enabled or not local_id.isascii() or not local_id.isdecimal():
            raise cherrypy.HTTPError(400, 'Choose a valid Emby instance and item.')
        selected[instance_id].append(local_id)
    return {instance_id: ','.join(ids) for instance_id, ids in selected.items()}


def table_page(fetch, kwargs, default_column, default_direction='asc', *, filters=None, history=False):
    args = kwargs.copy()
    if args.get('json_data'):
        try:
            request = json.loads(args['json_data'])
            order = [(request['columns'][int(item['column'])]['data'], item['dir']) for item in request['order']]
        except (ValueError, TypeError, KeyError, IndexError):
            raise cherrypy.HTTPError(400, 'Invalid table request.')
    else:
        order = [(args.get('order_column', default_column), args.get('order_dir', default_direction))]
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
    total_duration = 0
    inputs = filters if filters is not None else {item.id: None for item in instances.registry.enabled()}
    for item, result in over_instances(lambda value: fetch(args, value), inputs):
        if result and 'data' in result:
            for count in ('recordsTotal', 'recordsFiltered'):
                response[count] += result[count]
            response['data'].extend(annotate(item, result['data']))
            if history:
                total_duration += result['total_duration_seconds'] or 0
    response['data'].sort(key=lambda row: (row['instance_id'], row.get('row_id') or 0))
    for column, direction in reversed(order or [(default_column, default_direction)]):
        if history and column == 'duration':
            column = 'play_duration'
        response['data'].sort(key=lambda row: _table_sort_key(row.get(column)), reverse=direction == 'desc')
    response['data'] = response['data'][start:start + length]
    if history:
        page_duration = sum(helpers.cast_to_int(row.get('play_duration')) for row in response['data'])
        response.update(filter_duration=helpers.human_duration(page_duration, units='s'),
                        total_duration=helpers.human_duration(total_duration, units='s'))
    return response


def _table_sort_key(value):
    if isinstance(value, str):
        return (2, value.casefold())
    return (0, 0) if value is None else (1, value)


def recorded_rows(start, end, **filters):
    return [row for _, rows in over_instances(lambda: emby_analytics.history_rows(start, end, **filters)) for row in rows]


def dashboard_libraries(include_archived=False):
    def fetch():
        return datafactory.DataFactory().get_library_stats(tautullby.CONFIG.HOME_LIBRARY_CARDS, include_archived)

    output = defaultdict(list)
    for item, sections in over_instances(fetch):
        for kind, rows in (sections or {}).items():
            output[kind].extend(annotate(item, rows))
    for rows in output.values():
        rows.sort(key=lambda row: (-helpers.cast_to_int(row['count']), row['section_name'].casefold()))
    return output


_MEDIA_CARDS = {
    'top_movies': ('movie', 'Most Watched Movies'),
    'popular_movies': ('movie', 'Most Popular Movies'),
    'top_tv': ('series', 'Most Watched TV Shows'),
    'popular_tv': ('series', 'Most Popular TV Shows'),
}


def dashboard_stats(time_range, metric, count, include_archived=False):
    days = min(366, max(1, helpers.cast_to_int(time_range) or 30))
    limit = min(50, max(1, helpers.cast_to_int(count) or 10))
    metric = 'duration' if metric == 'duration' else 'plays'
    sort_field = 'total_duration' if metric == 'duration' else 'total_plays'
    enabled_cards = tautullby.CONFIG.HOME_STATS_CARDS
    cards = {}
    combined_cards = {*_MEDIA_CARDS, 'top_genres', 'most_concurrent'}
    source_cards = [key for key in enabled_cards if key not in combined_cards]

    def fetch():
        results = datafactory.DataFactory().get_home_stats(time_range=days, stats_type=metric, stats_count=sys.maxsize,
                                                           stats_cards=source_cards, include_archived=include_archived)
        linked = (database.MonitorDatabase().select('SELECT user_id, connect_account_id FROM users '
                                                   'WHERE connect_account_id IS NOT NULL') if 'top_users' in source_cards else [])
        return results or [], {str(row['user_id']): row['connect_account_id'] for row in linked}

    for item, (result, linked) in over_instances(fetch):
        for card in result:
            output = cards.setdefault(card['stat_id'], dict(card, rows=[]))
            rows = annotate(item, card['rows'])
            if card['stat_id'] == 'top_users':
                for row in rows:
                    row['connect_account_id'] = linked.get(str(row['user_id']))
            output['rows'].extend(rows)
    for key, card in cards.items():
        rows = card['rows']
        if key == 'top_users':
            rows = _sum_stat_rows(rows, emby_analytics.viewer_id)
        elif key == 'top_platforms':
            rows = _sum_stat_rows(rows, lambda row: row['platform'].casefold())
        order = 'last_watch' if key == 'last_watched' else 'users_watched' if key.startswith('popular') else sort_field
        card['rows'] = sorted(rows, key=lambda row: (helpers.cast_to_int(row.get(order)),
                                                    helpers.cast_to_int(row.get(sort_field))), reverse=True)[:limit]

    end = helpers.timestamp()
    start = end - days * 86400
    if combined_cards.intersection(enabled_cards):
        def history():
            return emby_analytics.history_rows(start, end, include_archived=include_archived,
                                               include_live='most_concurrent' in enabled_cards,
                                               grouping=tautullby.CONFIG.GROUP_HISTORY_TABLES)

        rows = [row for _, history_rows in over_instances(history) for row in history_rows]
        if 'top_genres' in enabled_cards:
            cards['top_genres'] = emby_analytics.genre_card((row for row in rows if not row['live']),
                                                           start, end, limit, combined=True)
        for ranking_metric, prefix in ((metric, 'top_'), ('viewers', 'popular_')):
            keys = [key for key in enabled_cards if key in _MEDIA_CARDS and key.startswith(prefix)]
            if not keys:
                continue
            rankings = emby_analytics.rankings((row for row in rows if not row['live']), start, end,
                                               ranking_metric, limit, include_art=True)
            for key in keys:
                kind, title = _MEDIA_CARDS[key]
                stats = []
                for row in rankings[kind]:
                    first = row['copies'][0]
                    stats.append(dict(first, title=row['title'], thumb=row['thumb'], art=row['art'],
                                      rating_key=first['rating_key'], grandparent_rating_key='', live=0,
                                      total_plays=row['plays'], total_duration=row['seconds'],
                                      users_watched=row['viewers'], sources=row['copies']))
                cards[key] = {'stat_id': key, 'stat_title': title, 'stat_type': sort_field, 'rows': stats}
        if 'most_concurrent' in enabled_cards:
            cards['most_concurrent'] = {'stat_id': 'most_concurrent', 'stat_title': 'Most Concurrent Streams',
                                        'rows': _concurrent_stats(rows, start, end)}
    return [cards[key] for key in enabled_cards if key in cards]


def _sum_stat_rows(rows, identity):
    merged = {}
    for row in rows:
        key = identity(row)
        sources = merged[key]['sources'] if key in merged else []
        source = {field: row[field] for field in ('instance_id', 'instance_name')}
        if source not in sources:
            sources.append(source)
        if key in merged:
            for metric in ('total_plays', 'total_duration'):
                merged[key][metric] = (merged[key][metric] or 0) + (row[metric] or 0)
        else:
            merged[key] = dict(row, sources=sources)
    return list(merged.values())


def _concurrent_stats(rows, start, end):
    events = defaultdict(list)
    titles = {None: 'Concurrent Streams', 'transcode': 'Concurrent Transcodes',
              'copy': 'Concurrent Direct Streams', 'direct play': 'Concurrent Direct Plays'}
    for row in rows:
        started, stopped = max(start, row['started']), min(end, row['stopped'])
        if started < stopped:
            for group in (None, row['transcode_decision'] or ''):
                events[group].extend(((started, 1), (stopped, -1)))
    output = []
    for group, title in titles.items():
        count = 0
        peak = {'title': title, 'count': 0, 'started': None, 'stopped': None}
        for timestamp, change in sorted(events[group]):
            if change == -1 and count == peak['count'] and peak['stopped'] is None:
                peak['stopped'] = timestamp
            count += change
            if count > peak['count']:
                peak.update(count=count, started=timestamp, stopped=None)
        if peak['count']:
            output.append(peak)
    return output


def _chart_inputs(user_id, time_range, monthly=False):
    filters = qualified_ids(user_id) or {item.id: None for item in instances.registry.enabled()}
    window = min(60 if monthly else 366, max(1, helpers.cast_to_int(time_range) or (12 if monthly else 30)))
    return filters, window


def concurrent_chart(graph, user_id, time_range):
    filters, window = _chart_inputs(user_id, time_range)
    rows = [row for _, result in over_instances(
        lambda local: graph.get_total_concurrent_streams_per_stream_type(
            time_range=window, user_id=local, records_only=True), filters) for row in (result or [])]
    return graph.concurrent_chart(rows, window)


def chart(fetch, user_id, time_range, *, monthly=False, ranked=False, user_ranking=False, **options):
    filters, window = _chart_inputs(user_id, time_range, monthly)
    if ranked:
        options['limit'] = -1
    if user_ranking:
        options['with_user_ids'] = True
    categories = {}
    totals = defaultdict(lambda: defaultdict(int))
    for item, data in over_instances(lambda local: fetch(time_range=window, user_id=local, **options), filters):
        if not data:
            continue
        labels = [str(label or 'Unknown') for label in data['categories']]
        keys = [(item.id, uid) for uid in data['user_ids']] if user_ranking else labels
        if user_ranking:
            labels = [f'{label} ({item.name})' for label in labels]
        categories.update(zip(keys, labels))
        for series in data['series']:
            for key, value in zip(keys, series['data']):
                totals[series['name']][key] += value or 0
    keys = list(categories)
    if ranked:
        keys.sort(key=lambda key: (-sum(values[key] for values in totals.values()), categories[key]))
        keys = keys[:10]
    return {'categories': [categories[key] for key in keys], 'series': [
        {'name': name, 'data': [values[key] for key in keys]} for name, values in totals.items()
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
