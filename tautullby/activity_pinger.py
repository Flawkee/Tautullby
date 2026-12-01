# This file is part of Tautullby.
#
#  Tautullby is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Tautullby is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Tautullby.  If not, see <http://www.gnu.org/licenses/>.

import threading
from datetime import datetime, timezone
from itertools import count

import tautullby
from tautullby import instances
from tautullby import activity_handler
from tautullby import activity_processor
from tautullby import database
from tautullby import common, datafactory
from tautullby import helpers
from tautullby import logger
from tautullby import notification_handler
from tautullby import emby_accounts
from tautullby import pmsconnect
from tautullby import web_socket


monitor_lock = threading.Lock()
ext_ping_count = 0
ext_ping_error = None
int_ping_count = 0
library_lock = threading.Lock()
library_cursor = {}
_added_types = 'Movie,Series,Season,Episode,MusicArtist,MusicAlbum,Audio,MusicVideo,Video'


def check_active_sessions(ws_request=False):
    if instances.current() and not instances.current().enabled:
        return

    with instances.scoped_value('monitor_lock', monitor_lock, threading.Lock):
        monitor_db = database.MonitorDatabase()
        monitor_process = activity_processor.ActivityProcessor()
        db_streams = monitor_process.get_sessions(include_stale_paused=True)

        session_list = pmsconnect.PmsConnect().get_current_activity(include_stale_paused=True)

        logger.debug("Tautullby Monitor :: Checking for active streams.")

        if session_list:
            media_container = session_list['sessions']
            now = helpers.timestamp()

            # Check our temp table for what we must do with the new streams
            for stream in db_streams:
                if any(d['session_key'] == str(stream['session_key']) and d['rating_key'] == str(stream['rating_key'])
                       for d in media_container):
                    # The user's session is still active
                    for session in media_container:
                        if session['session_key'] == str(stream['session_key']) and \
                                session['rating_key'] == str(stream['rating_key']):
                            # The user is still playing the same media item
                            # Here we can check the play states
                            if session['state'] == 'paused' and stream['state'] == 'paused':
                                if helpers.cast_to_int(session['view_offset']) != helpers.cast_to_int(stream['view_offset']):
                                    monitor_process.set_session_last_paused(stream['session_key'], timestamp=now)
                                elif not stream['last_paused']:
                                    paused_at = min(session.get('_emby_last_activity_at', now), now)
                                    monitor_process.set_session_last_paused(stream['session_key'], timestamp=paused_at)
                            if session['state'] != stream['state']:
                                if session['state'] == 'paused':
                                    monitor_process.set_session_last_paused(
                                        session_key=stream['session_key'], timestamp=now)
                                    logger.info("Tautullby Monitor :: Session %s paused." % stream['session_key'])

                                    tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_pause'})

                                if session['state'] == 'playing' and stream['last_paused']:
                                    monitor_process.set_session_last_paused(session_key=stream['session_key'])
                                    logger.info("Tautullby Monitor :: Session %s resumed." % stream['session_key'])

                                    tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_resume'})

                                if session['state'] == 'buffering':
                                    logger.info("Tautullby Monitor :: Session %s is buffering." % stream['session_key'])

                                if session['state'] == 'error':
                                    logger.info("Tautullby Monitor :: Session %s encountered an error." % stream['session_key'])

                                    tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_error'})

                            if session['state'] == 'buffering' and tautullby.CONFIG.BUFFER_THRESHOLD > 0:
                                # The stream is buffering so we need to increment the buffer_count
                                # We're going just increment on every monitor ping,
                                # would be difficult to keep track otherwise
                                monitor_db.action("UPDATE sessions SET buffer_count = buffer_count + 1 "
                                                  "WHERE session_key = ? AND rating_key = ?",
                                                  [stream['session_key'], stream['rating_key']])

                                # Check the current buffer count and last buffer to determine if we should notify
                                buffer_values = monitor_db.select("SELECT buffer_count, buffer_last_triggered "
                                                                  "FROM sessions "
                                                                  "WHERE session_key = ? AND rating_key = ?",
                                                                  [stream['session_key'], stream['rating_key']])

                                if buffer_values[0]['buffer_count'] >= tautullby.CONFIG.BUFFER_THRESHOLD:
                                    # Push any notifications -
                                    # Push it on it's own thread so we don't hold up our db actions
                                    # Our first buffer notification
                                    if buffer_values[0]['buffer_count'] == tautullby.CONFIG.BUFFER_THRESHOLD:
                                        logger.info("Tautullby Monitor :: User '%s' has triggered a buffer warning."
                                                    % stream['user'])
                                        # Set the buffer trigger time
                                        monitor_db.action("UPDATE sessions "
                                                          "SET buffer_last_triggered = strftime('%s', 'now') "
                                                          "WHERE session_key = ? AND rating_key = ?",
                                                          [stream['session_key'], stream['rating_key']])

                                        tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_buffer'})

                                    else:
                                        # Subsequent buffer notifications after wait time
                                        if helpers.timestamp() > buffer_values[0]['buffer_last_triggered'] + \
                                                tautullby.CONFIG.BUFFER_WAIT:
                                            logger.info("Tautullby Monitor :: User '%s' has triggered multiple buffer warnings."
                                                    % stream['user'])
                                            # Set the buffer trigger time
                                            monitor_db.action("UPDATE sessions "
                                                              "SET buffer_last_triggered = strftime('%s', 'now') "
                                                              "WHERE session_key = ? AND rating_key = ?",
                                                              [stream['session_key'], stream['rating_key']])

                                            tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_buffer'})

                                logger.debug("Tautullby Monitor :: Session %s is buffering. Count is now %s. Last triggered %s."
                                             % (stream['session_key'],
                                                buffer_values[0]['buffer_count'],
                                                buffer_values[0]['buffer_last_triggered']))

                            handler = activity_handler.ActivityHandler({
                                'sessionKey': session['session_key'], 'ratingKey': session['rating_key'],
                                'state': session['state'], 'viewOffset': helpers.cast_to_int(session['view_offset']),
                            })
                            handler.session = session
                            handler.db_session = stream
                            if session['state'] == 'playing':
                                handler.check_markers()
                            handler.check_watched()
                            if session['transcode_decision'] != stream['transcode_decision']:
                                tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_change'})

                else:
                    # The user has stopped playing a stream
                    if stream['state'] != 'stopped':
                        logger.info("Tautullby Monitor :: Session %s stopped." % stream['session_key'])

                        if not stream['stopped']:
                            # Set the stream stop time
                            stream['stopped'] = helpers.timestamp()
                            monitor_db.action("UPDATE sessions SET stopped = ?, state = ? "
                                              "WHERE session_key = ? AND rating_key = ?",
                                              [stream['stopped'], 'stopped', stream['session_key'], stream['rating_key']])

                        if stream.get('last_paused'):
                            stream['paused_counter'] = (stream.get('paused_counter') or 0) + max(
                                0, stream['stopped'] - max(stream['last_paused'], stream['started'] or 0))
                            monitor_process.set_session_last_paused(session_key=stream['session_key'])
                        activity_handler.delete_metadata_cache(helpers.cast_to_int(stream['session_key']))

                        progress_percent = helpers.get_percent(stream['view_offset'], stream['duration'])
                        notify_states = notification_handler.get_notify_state(session=stream)
                        if (stream['media_type'] == 'movie' and progress_percent >= tautullby.CONFIG.MOVIE_WATCHED_PERCENT or
                            stream['media_type'] == 'episode' and progress_percent >= tautullby.CONFIG.TV_WATCHED_PERCENT or
                            stream['media_type'] == 'track' and progress_percent >= tautullby.CONFIG.MUSIC_WATCHED_PERCENT) \
                            and not any(d['notify_action'] == 'on_watched' for d in notify_states):
                            logger.info("Tautullby Monitor :: Session %s watched." % stream['session_key'])
                            tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_watched'})

                        tautullby.NOTIFY_QUEUE.put({'stream_data': stream.copy(), 'notify_action': 'on_stop'})

                    # Write the item history on playback stop
                    row_id = monitor_process.write_session_history(session=stream)

                    if row_id:
                        # If session is written to the database successfully, remove the session from the session table
                        logger.debug("Tautullby Monitor :: Removing sessionKey %s ratingKey %s from session queue"
                                     % (stream['session_key'], stream['rating_key']))
                        monitor_process.delete_session(row_id=row_id)
                    else:
                        stream['write_attempts'] += 1

                        if stream['write_attempts'] < tautullby.CONFIG.SESSION_DB_WRITE_ATTEMPTS:
                            logger.warn("Tautullby Monitor :: Failed to write sessionKey %s ratingKey %s to the database. " \
                                        "Will try again on the next pass. Write attempt %s."
                                        % (stream['session_key'], stream['rating_key'], str(stream['write_attempts'])))
                            monitor_process.increment_write_attempts(session_key=stream['session_key'])
                        else:
                            logger.warn("Tautullby Monitor :: Failed to write sessionKey %s ratingKey %s to the database. " \
                                        "Removing session from the database. Write attempt %s."
                                        % (stream['session_key'], stream['rating_key'], str(stream['write_attempts'])))
                            logger.debug("Tautullby Monitor :: Removing sessionKey %s ratingKey %s from session queue"
                                         % (stream['session_key'], stream['rating_key']))
                            monitor_process.delete_session(session_key=stream['session_key'])

            # Process the newly received session data
            for session in media_container:
                paused_at = min(session.pop('_emby_last_activity_at', now), now)
                stale_paused = session['state'] == 'paused' and paused_at <= now - common.STALE_PAUSE_SECONDS
                new_session = monitor_process.write_session(session, notify=not stale_paused)

                if new_session:
                    if session['state'] == 'paused':
                        monitor_process.set_session_last_paused(
                            session_key=session['session_key'], timestamp=paused_at)
                    logger.info("Tautullby Monitor :: Session %s started by user %s (%s) with ratingKey %s (%s)%s."
                                % (str(session['session_key']), str(session['user_id']), session['username'],
                                   str(session['rating_key']), session['full_title'], '[Live TV]' if session['live'] else ''))

            return True

        logger.debug("Tautullby Monitor :: Unable to read session list.")
        return False


def _created_at(item):
    try:
        date = datetime.fromisoformat(item.get('DateCreated', ''))
        return date.timestamp() if date.tzinfo else date.replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0


def _queue_added(client, rating_key):
    if not str(rating_key).isdigit():
        return
    if int(rating_key) in activity_handler.RECENTLY_ADDED_QUEUE:
        return
    if (activity_handler.scheduler().get_job('rating_key-{}'.format(rating_key))
            or datafactory.DataFactory().get_recently_added_item(rating_key)):
        return
    item = client.get_metadata_details(rating_key=rating_key)
    if not item:
        return
    media_type = item['media_type']
    media_code = next((key for key, kind in common.MEDIA_TYPE_VALUES.items() if kind == media_type), None)
    parent = item.get('parent_rating_key')
    root = item.get('grandparent_rating_key')
    if ((media_type in ('episode', 'track') and not (parent and root))
            or (media_type in ('season', 'album') and not parent)
            or media_type not in ('movie', 'show', 'artist', 'episode', 'track', 'season', 'album')):
        activity_handler.schedule_callback('rating_key-{}'.format(rating_key),
                                           func=activity_handler.on_created, args=[rating_key],
                                           seconds=tautullby.CONFIG.NOTIFY_RECENTLY_ADDED_DELAY)
        return
    activity_handler.TimelineHandler({
        'itemID': rating_key, 'parentItemID': parent, 'rootItemID': root,
        'identifier': 'com.emby_app.plugins.library', 'state': 0, 'metadataState': 'created',
        'type': media_code, 'sectionID': item.get('section_id'), 'title': item.get('title', ''),
    }).process()


def check_recently_added(items_added=None):
    if not tautullby.CONFIG.PMS_TOKEN or (instances.current() and not instances.current().enabled):
        return
    client = pmsconnect.PmsConnect()
    with instances.scoped_value('library_lock', library_lock, threading.Lock):
        if items_added is not None:
            for rating_key in dict.fromkeys(str(value) for value in items_added):
                _queue_added(client, rating_key)
            return

        # Walk newest-first until the previous timestamp, with tie handling and
        # pagination so a large library scan does not drop additions.
        target = (client.url, tautullby.CONFIG.PMS_IDENTIFIER)
        watermark, seen = library_cursor.get(target, (0, set()))
        newest, newest_ids = watermark, set(seen)
        added = {}
        page_size = 100
        for start in count(step=page_size):
            result = client._get('/Items', Recursive='true', IncludeItemTypes=_added_types,
                                 SortBy='DateCreated', SortOrder='Descending',
                                 Fields='DateCreated', StartIndex=start, Limit=page_size)
            if not isinstance(result, dict):
                return
            rows = result.get('Items') or []
            reached_watermark = False
            for item in rows:
                item_id = str(item.get('Id', ''))
                created = _created_at(item)
                if created < watermark:
                    reached_watermark = True
                    break
                if created > newest:
                    newest, newest_ids = created, set()
                if created == newest:
                    newest_ids.add(item_id)
                if watermark and (created > watermark or item_id not in seen):
                    added[item_id] = created
            if reached_watermark or len(rows) < page_size or (not watermark and not newest):
                break
            if not watermark and rows and _created_at(rows[-1]) < newest:
                break
        for rating_key in sorted(added, key=added.get):
            _queue_added(client, rating_key)
        library_cursor[target] = (newest, newest_ids)


def check_remote_access():
    client = pmsconnect.PmsConnect()
    status = client.get_server_response()
    if status:
        activity_handler.ReachabilityHandler({'reachability': not status['reason']}).process()


def connect_server(log=True, startup=False):
    if instances.current() and not instances.current().enabled:
        return
    if log and not startup:
        logger.info("Tautullby Monitor :: Attempting to reconnect Emby server...")

    try:
        web_socket.start_thread()
    except Exception as e:
        logger.exception("Websocket :: Unable to open connection: %s." % e)


def check_server_updates():

    with instances.scoped_value('monitor_lock', monitor_lock, threading.Lock):
        logger.info("Tautullby Monitor :: Checking for PMS updates...")

        emby_tv = emby_accounts.EmbyAccounts()
        download_info = emby_tv.get_emby_update()

        if download_info:
            logger.info("Tautullby Monitor :: Current PMS version: %s", tautullby.CONFIG.PMS_VERSION)

            if download_info['update_available']:
                logger.info("Tautullby Monitor :: PMS update available version: %s", download_info['version'])

                tautullby.NOTIFY_QUEUE.put({'notify_action': 'on_pmsupdate', 'pms_download_info': download_info})

            else:
                logger.info("Tautullby Monitor :: No PMS update available.")
