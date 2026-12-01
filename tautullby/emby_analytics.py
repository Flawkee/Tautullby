"""Recorded playback analytics, shared by graphs and private recaps."""

from collections import defaultdict
import json
import unicodedata

from tautullby import database, instances, newsletter_reporting, session


def history_rows(start, end, media_type='', section_id='', user_id='', device='', include_archived=False, include_live=False,
                 grouping=True):
    filters = ['h.started < ?', 'h.stopped > ?', 'COALESCE(u.deleted_user, 0) = 0',
               'COALESCE(l.deleted_section, 0) = 0']
    if not include_live:
        filters.append('COALESCE(h.live, 0) = 0')
    if not include_archived:
        filters.extend(('COALESCE(u.is_archived, 0) = 0', 'COALESCE(l.is_archived, 0) = 0'))
    current = instances.current()
    import tautullby
    args = [tautullby.CONFIG.PMS_IDENTIFIER, end, start]
    if media_type == 'series':
        media_type = 'episode'
    own_user = session.get_session_user_id()
    if own_user:
        filters.append('h.user_id = ?')
        args.append(own_user)
    for column, value in (('h.media_type', media_type), ('h.section_id', section_id),
                          ('h.user_id', user_id), ('h.player', device)):
        if value not in ('', None):
            filters.append(f'{column} = ?')
            args.append(value)
    reference = 'h.reference_id' if grouping else 'NULL AS reference_id'
    rows = database.MonitorDatabase().select(
        f'SELECT h.id, {reference}, h.rating_key, h.grandparent_rating_key, h.media_type, '
        'h.user_id, h.user, h.player, h.section_id, h.started, h.stopped, h.paused_counter, '
        'm.title, m.grandparent_title, m.genres, m.thumb, m.grandparent_thumb, m.art, m.guid, h.live, sm.transcode_decision, '
        'COALESCE(grouping.provider_ids, "[]") AS provider_ids, grouping.genres AS series_genres, '
        'u.connect_account_id '
        'FROM session_history h JOIN session_history_metadata m ON m.id = h.id '
        'LEFT JOIN session_history_media_info sm ON sm.id = h.id '
        'LEFT JOIN users u ON u.user_id = h.user_id '
        'LEFT JOIN library_sections l ON l.section_id = h.section_id AND l.server_id = ? '
        'LEFT JOIN emby_item_identity grouping ON grouping.item_id = CASE '
        'WHEN h.media_type = \'episode\' THEN h.grandparent_rating_key ELSE h.rating_key END '
        'WHERE ' + ' AND '.join(filters), args)
    if current:
        for row in rows:
            row['instance_id'], row['instance_name'] = current.id, current.name
    return rows


def _play_id(row):
    return (row.get('instance_id'), row['user_id'], row['rating_key'], row.get('reference_id') or row['id'])


def genres(rows, start, end, limit=10, metric='duration', *, include_sources=False):
    categories = defaultdict(lambda: {'label': '', 'seconds': 0.0, 'plays': set(), 'sources': {}})
    for row in rows:
        seconds = newsletter_reporting._viewing_seconds(row, start, end)
        if not seconds:
            continue
        tags = row.get('genres') or (row.get('series_genres') if row['media_type'] == 'episode' else '') or ''
        tags = {normalized.casefold(): normalized for value in tags.split(';')
                if (normalized := unicodedata.normalize('NFC', value.strip()))}
        for key, label in (tags or {'': 'Untagged'}).items():
            category = categories[key]
            category['label'] = min(category['label'] or label, label)
            category['seconds'] += seconds
            if start < row['stopped'] <= end:
                category['plays'].add(_play_id(row))
                if include_sources and row.get('instance_id'):
                    category['sources'][row['instance_id']] = row['instance_name']
    result = []
    for value in categories.values():
        genre = {'label': value['label'], 'seconds': round(value['seconds']), 'plays': len(value['plays'])}
        if include_sources:
            genre['sources'] = [dict(instance_id=identifier, instance_name=name)
                                for identifier, name in sorted(value['sources'].items(), key=lambda item: item[1].casefold())]
        result.append(genre)
    field = 'plays' if metric == 'plays' else 'seconds'
    return sorted(result, key=lambda row: (-row[field], row['label'].casefold()))[:limit]


def genre_card(rows, start, end, limit, combined=False):
    ranking = genres(rows, start, end, limit, metric='plays', include_sources=combined)
    return {'stat_id': 'top_genres', 'stat_title': 'Top Genres by Play Count', 'stat_type': 'total_plays',
            'rows': [dict(title=row['label'], total_plays=row['plays'], sources=row.get('sources', []))
                     for row in ranking if row['plays']]}


def viewer_id(row):
    return (('connect', row['connect_account_id']) if row.get('connect_account_id')
            else ('instance', row.get('instance_id'), row['user_id']))


def rankings(rows, start, end, metric='plays', limit=10, *, include_art=False):
    copies = {}
    for row in rows:
        media_type = row['media_type']
        if media_type not in ('movie', 'episode'):
            continue
        rating_key = row['grandparent_rating_key'] if media_type == 'episode' else row['rating_key']
        if not rating_key:
            continue
        kind = 'series' if media_type == 'episode' else 'movie'
        key = (row.get('instance_id'), kind, str(rating_key))
        if key not in copies:
            copies[key] = {'title': row['grandparent_title'] if kind == 'series' else row['title'], 'type': kind,
                           'copies': [{ 'instance_id': key[0], 'instance_name': row.get('instance_name'),
                                        'rating_key': rating_key }], 'seconds': 0.0, 'plays': set(),
                           'thumb': row.get('grandparent_thumb' if kind == 'series' else 'thumb') or '',
                           'art': row.get('art') or '',
                           'viewers': set(), 'providers': {tuple(entry) for entry in json.loads(row['provider_ids'])}}
        item = copies[key]
        seconds = newsletter_reporting._viewing_seconds(row, start, end)
        item['seconds'] += seconds
        if seconds:
            item['viewers'].add(viewer_id(row))
        if seconds and start < row['stopped'] <= end:
            item['plays'].add(_play_id(row))

    output = []
    for family in matching_media_items({key: item['providers'] for key, item in copies.items()}):
        items = [copies[member] for member in family]
        result = {'title': items[0]['title'], 'type': items[0]['type'],
                  'seconds': round(sum(item['seconds'] for item in items)),
                  'plays': len(set().union(*(item['plays'] for item in items))),
                  'viewers': len(set().union(*(item['viewers'] for item in items))),
                  'copies': [copy for item in items for copy in item['copies']]}
        if include_art:
            result.update(thumb=items[0]['thumb'], art=items[0]['art'])
        output.append(result)
    field = {'plays': 'plays', 'viewers': 'viewers'}.get(metric, 'seconds')
    return {kind: sorted((row for row in output if row['type'] == kind),
                         key=lambda row: (-row[field], (row['title'] or '').casefold()))[:limit]
            for kind in ('movie', 'series')}


def matching_media_items(providers_by_item):
    """Group (instance, media type, item ID) keys with matching, non-conflicting provider IDs."""
    groups = defaultdict(set)
    for key, providers in providers_by_item.items():
        for provider in providers:
            groups[(key[1], *provider)].add(key)

    remaining = set(providers_by_item)
    while remaining:
        key = min(remaining)
        component = {key}
        pending = [key]
        while pending:
            related = set().union(*(groups[(key[1], *provider)] for provider in providers_by_item[pending.pop()]))
            pending.extend(related - component)
            component.update(related)
        remaining.difference_update(component)
        ids = defaultdict(set)
        for member in component:
            for provider, identifier in providers_by_item[member]:
                ids[provider].add(identifier)
        if any(len(values) > 1 for values in ids.values()):
            yield from ((member,) for member in sorted(component))
        else:
            yield tuple(sorted(component))


def remember_items(client, keys):
    keys = list(dict.fromkeys(str(key) for key in keys if key))
    if not keys:
        return
    db = database.MonitorDatabase()
    for offset in range(0, len(keys), 100):
        result = client._get('/Items', Ids=','.join(keys[offset:offset + 100]), Recursive='true',
                             Fields='ProviderIds,Genres')
        if not isinstance(result, dict):
            continue
        with db.transaction():
            for item in result.get('Items', []):
                if not item.get('Id') or item.get('Type') not in ('Movie', 'Series'):
                    continue
                providers = sorted((name.casefold(), str(value).strip().casefold())
                                   for name, value in (item.get('ProviderIds') or {}).items()
                                   if name.casefold() in ('imdb', 'tmdb', 'tvdb') and value)
                db.upsert('emby_item_identity', {'provider_ids': json.dumps(providers),
                                                'genres': ';'.join(item.get('Genres') or [])},
                          {'item_id': str(item['Id'])})


def refresh_items():
    from tautullby.emby import EmbyClient

    client = EmbyClient()
    db = database.MonitorDatabase()
    keys = db.select("SELECT DISTINCT CASE WHEN media_type = 'episode' THEN grandparent_rating_key "
                     "ELSE rating_key END AS item_id FROM session_history WHERE media_type IN ('movie', 'episode')")
    remember_items(client, [row['item_id'] for row in keys])
