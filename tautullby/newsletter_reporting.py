"""Calendar windows, playback totals, and eligible Emby episodes for newsletters."""

from collections import defaultdict
from datetime import timezone
from itertools import count
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import arrow

import tautullby
from tautullby import database, helpers
from tautullby.emby_users import emby_user_id


def timezone_for(value):
    if not value or value == 'system':
        return tautullby.SYS_TIMEZONE or timezone.utc
    return ZoneInfo(value)


def valid_schedule(config, frequencies):
    try:
        hour, minute = map(int, config['send_time'].split(':'))
        timezone_for(config['send_timezone'])
        return (0 <= hour <= 23 and 0 <= minute <= 59
                and 0 <= config['week_start'] <= 6 and config['frequency'] in frequencies)
    except (AttributeError, TypeError, ValueError, ZoneInfoNotFoundError):
        return False


def calendar_cron(config):
    hour, minute = map(int, config['send_time'].split(':'))
    frequency = config['frequency']
    return '{} {} {} {} {}'.format(
        minute, hour, '*' if frequency == 'weekly' else 1,
        1 if frequency == 'yearly' else '*',
        (config['week_start'] + 1) % 7 if frequency == 'weekly' else '*',
    )


def calendar_window(config, now=None):
    now = (now if now is not None else arrow.utcnow()).to(timezone_for(config['send_timezone']))
    frequency = config['frequency']
    if frequency == 'weekly':
        end = now.floor('day').shift(days=-((now.weekday() - config['week_start']) % 7))
        return end.shift(weeks=-1), end
    if frequency == 'monthly':
        end = now.floor('month')
        return end.shift(months=-1), end
    end = now.floor('year')
    return end.shift(years=-1), end


def history_in_window(start, end):
    return database.MonitorDatabase().select(
        "SELECT h.id, h.reference_id, h.user_id, h.media_type, h.rating_key, h.section_id, "
        "h.grandparent_rating_key, h.started, h.stopped, h.paused_counter, h.view_offset, "
        "m.title, m.grandparent_title, m.thumb, m.grandparent_thumb, m.duration, m.genres, "
        "i.genres AS series_genres, "
        "m.marker_credits_first, m.marker_credits_final "
        "FROM session_history h JOIN session_history_metadata m ON m.id = h.id "
        "JOIN users u ON u.user_id = h.user_id "
        "LEFT JOIN emby_item_identity i ON i.item_id = h.grandparent_rating_key "
        "WHERE h.started < ? AND h.stopped > ? AND h.media_type IN ('movie', 'episode') "
        "AND COALESCE(h.live, 0) = 0 AND h.user_id > 0 "
        "AND COALESCE(u.deleted_user, 0) = 0 AND COALESCE(u.is_archived, 0) = 0 "
        "AND NOT EXISTS (SELECT 1 FROM library_sections l WHERE l.section_id = h.section_id "
        "AND l.server_id = ? AND COALESCE(l.is_archived, 0) = 1)",
        [end, start, tautullby.CONFIG.PMS_IDENTIFIER],
    )


def coverage_start():
    row = database.MonitorDatabase().select_single(
        "SELECT MIN(started) AS started FROM session_history WHERE started > 0")
    return row and row['started']


def minutes(seconds):
    return round(seconds / 60)


def qualified(row):
    return helpers.check_watched(
        row['media_type'], row['view_offset'] or 0, row['duration'] or 0,
        row['marker_credits_first'], row['marker_credits_final'],
    )


def _viewing_seconds(row, start, end):
    elapsed = row['stopped'] - row['started']
    if elapsed <= 0:
        return 0
    overlap = max(0, min(row['stopped'], end) - max(row['started'], start))
    played = max(0, elapsed - max(0, row['paused_counter'] or 0))
    # Historical rows contain total paused time for the session. Allocate it
    # proportionally only when a session overlaps a calendar boundary.
    return overlap * played / elapsed


def summarize(rows, start, end, limit=5):
    movies, episodes, series, viewers = set(), set(), set(), set()
    movie_seconds = episode_seconds = 0
    rankings = {'movie': {}, 'series': {}}

    for row in rows:
        seconds = _viewing_seconds(row, start, end)
        if seconds:
            viewers.add(row['user_id'])
        media_type = row['media_type']
        if media_type == 'movie':
            movie_seconds += seconds
        else:
            episode_seconds += seconds

        if not start < row['stopped'] <= end or not qualified(row):
            continue

        if media_type == 'movie':
            movies.add(row['rating_key'])
            item_key, title, thumb = row['rating_key'], row['title'], row['thumb']
            kind = 'movie'
        else:
            episodes.add(row['rating_key'])
            item_key = row['grandparent_rating_key']
            if not item_key:
                continue
            series.add(item_key)
            title, thumb = row['grandparent_title'], row['grandparent_thumb']
            kind = 'series'

        if not item_key or not title:
            continue
        entry = rankings[kind].setdefault(item_key, {
            'id': item_key, 'title': title, 'thumb': thumb, 'viewers': set(), 'plays': set(),
        })
        entry['viewers'].add(row['user_id'])
        entry['plays'].add((row['user_id'], row['rating_key'], row['reference_id'] or row['id']))

    def top(kind):
        entries = [dict(row, viewers=len(row['viewers']), plays=len(row['plays']))
                   for row in rankings[kind].values()]
        return sorted(entries, key=lambda row: (-row['viewers'], -row['plays'], row['title'].casefold()))[:limit]

    return {
        'movies': len(movies), 'movie_minutes': minutes(movie_seconds),
        'series': len(series), 'episodes': len(episodes), 'episode_minutes': minutes(episode_seconds),
        'total_minutes': minutes(movie_seconds + episode_seconds), 'active_viewers': len(viewers),
        'has_viewing': bool(movie_seconds or episode_seconds or movies or episodes),
        'top_movies': top('movie'), 'top_series': top('series'),
    }


def comparison(rows, user_id, start, end):
    by_user = defaultdict(list)
    for row in rows:
        if row['user_id'] != user_id:
            by_user[row['user_id']].append(row)
    totals = [summarize(group, start, end, limit=0) for group in by_user.values()]
    totals = [row for row in totals if row['has_viewing']]
    if len(totals) < 2:
        return None
    metrics = ('movies', 'movie_minutes', 'series', 'episodes', 'episode_minutes', 'total_minutes')
    return {'viewers': len(totals), **{key: round(sum(row[key] for row in totals) / len(totals), 1)
                                     for key in metrics}}


def busiest_month(rows, start, end, timezone):
    first = arrow.get(start).to(timezone).floor('month')
    month_seconds = []
    while first.timestamp() < end:
        next_month = first.shift(months=1)
        seconds = sum(_viewing_seconds(row, max(start, first.timestamp()), min(end, next_month.timestamp()))
                      for row in rows)
        month_seconds.append((seconds, first.format('MMMM YYYY')))
        first = next_month
    best = max(month_seconds, default=(0, ''), key=lambda month: month[0])
    return {'month': best[1], 'minutes': minutes(best[0])} if best[0] else None


def native_users(client):
    rows = client._get('/Users')
    if not isinstance(rows, list):
        return {}
    return {emby_user_id(row['Id']): row['Id'] for row in rows
            if row.get('Id') and not (row.get('Policy') or {}).get('IsDisabled')}


def user_items(client, native_id, keys, user_data=False):
    found = {}
    for chunk in helpers.chunk(list(dict.fromkeys(str(key) for key in keys if key)), 100):
        result = client._get(
            f'/Users/{native_id}/Items', Ids=','.join(chunk), Recursive='true',
            EnableUserData='true' if user_data else 'false', EnableTotalRecordCount='false', Limit=len(chunk),
        )
        if isinstance(result, dict):
            found.update({str(item['Id']): item for item in result.get('Items', []) if item.get('Id')})
    return found


def visible_history(rows, recipient, client, native_id):
    allowed = set(recipient['shared_libraries'])
    scoped = [row for row in rows if str(row['section_id']) in allowed]
    if not recipient['is_restricted']:
        return scoped
    if not native_id:
        return []
    visible = user_items(client, native_id, (row['rating_key'] for row in scoped))
    return [row for row in scoped if str(row['rating_key']) in visible]


def new_episodes(client, start, end):
    episodes = []
    for offset in count(step=100):
        result = client._get(
            '/Items', IncludeItemTypes='Episode', Recursive='true', Fields='DateCreated',
            SortBy='DateCreated', SortOrder='Descending', StartIndex=offset, Limit=100,
        )
        if not isinstance(result, dict):
            return []
        rows = result.get('Items') or []
        for item in rows:
            try:
                added_at = arrow.get(item['DateCreated']).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if added_at < start:
                return episodes
            if added_at < end and item.get('Id') and item.get('SeriesId'):
                episodes.append(item)
        if len(rows) < 100:
            return episodes


def catch_up(client, user_id, native_id, episodes):
    if not native_id or not episodes:
        return []
    db = database.MonitorDatabase()
    following = db.select(
        "SELECT DISTINCT grandparent_rating_key AS id FROM session_history "
        "WHERE user_id = ? AND media_type = 'episode' AND COALESCE(live, 0) = 0 AND stopped > started",
        [user_id],
    )
    following = {str(row['id']) for row in following if row['id']}
    notified = {str(row['episode_id']) for row in db.select(
        'SELECT episode_id FROM newsletter_seen_episodes WHERE user_id = ?', [user_id])}
    candidates = {str(item['Id']): item for item in episodes
                  if str(item['SeriesId']) in following and str(item['Id']) not in notified}
    if not candidates:
        return []

    watched = set()
    for chunk in helpers.chunk(list(candidates), 100):
        ids = ','.join('?' for _ in chunk)
        history = db.select(
            'SELECT h.media_type, h.rating_key, h.view_offset, m.duration, '
            'm.marker_credits_first, m.marker_credits_final FROM session_history h '
            'JOIN session_history_metadata m ON m.id = h.id WHERE h.user_id = ? '
            f"AND h.rating_key IN ({ids}) AND h.media_type = 'episode' "
            'UNION ALL SELECT media_type, rating_key, view_offset, duration, NULL, NULL '
            f"FROM sessions WHERE user_id = ? AND rating_key IN ({ids}) AND media_type = 'episode'",
            [user_id, *chunk, user_id, *chunk],
        )
        watched.update(str(row['rating_key']) for row in history if qualified(row))
    status = user_items(client, native_id, (key for key in candidates if key not in watched), user_data=True)
    result = []
    for key, item in candidates.items():
        user_data = status.get(key, {}).get('UserData')
        if not isinstance(user_data, dict) or user_data.get('Played') is not False:
            continue
        series_id = str(item['SeriesId'])
        series_thumb = f"/Items/{quote(series_id, safe='')}/Images/Primary"
        if item.get('SeriesPrimaryImageTag'):
            series_thumb += '?' + urlencode({'tag': item['SeriesPrimaryImageTag']})
        result.append({'id': key, 'title': item.get('Name') or 'Episode',
                       'series': item.get('SeriesName') or '', 'season': item.get('ParentIndexNumber'),
                       'episode': item.get('IndexNumber'), 'series_id': series_id, 'series_thumb': series_thumb})
    return sorted(result, key=lambda episode: (episode['series'].casefold(),
                                               episode['season'] or 0, episode['episode'] or 0))
