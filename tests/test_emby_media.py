from datetime import datetime, timezone
from queue import Queue

import pytest

import tautullby
from tautullby import activity_pinger, activity_processor, common, helpers, webserve
from tautullby.emby_users import emby_user_id
from tautullby.media_objects import EmbyObjects
from tautullby.pmsconnect import PmsConnect


NATIVE_USER_ID = 'e9874f4d-75bc-4501-b959-1a4ee0d874ac'
NATIVE_SESSION_ID = '4cc74ddfda934c3cb56ecec8693b1a89'
MOVIE = {
    'Id': '143',
    'Type': 'Movie',
    'Name': 'Example movie',
    'Path': '/media/movies/Example/movie.mkv',
    'RunTimeTicks': 72_000_000_000,
    'DateCreated': '2025-07-11T08:30:00Z',
    'Container': 'mkv',
    'Bitrate': 8_000_000,
    'ImageTags': {'Primary': 'img123'},
    'ProviderIds': {'Imdb': 'tt1234567'},
    'Chapters': [
        {'MarkerType': 'IntroStart', 'StartPositionTicks': 200_000_000},
        {'MarkerType': 'IntroEnd', 'StartPositionTicks': 400_000_000},
        {'MarkerType': 'CreditsStart', 'StartPositionTicks': 71_000_000_000},
    ],
    'People': [{'Type': 'Director', 'Name': 'Example director'}],
    'Genres': ['Drama'],
    'Tags': ['Test tag'],
    'MediaStreams': [
        {'Type': 'Video', 'Index': 0, 'Codec': 'hevc', 'Width': 1920, 'Height': 1080},
        {'Type': 'Audio', 'Index': 1, 'Codec': 'aac', 'Channels': 2, 'IsDefault': True},
        {'Type': 'Subtitle', 'Index': 2, 'Codec': 'srt', 'Language': 'eng'},
    ],
}
FOLDER = {
    'ItemId': '14',
    'Name': 'Movies',
    'CollectionType': 'movies',
    'Locations': ['/media/movies'],
}


def test_export_objects_read_media_and_stream_details_from_emby(app_config, monkeypatch):
    def get(backend, path, **params):
        if path == '/Library/VirtualFolders':
            return [FOLDER]
        if path == '/Items':
            return {'Items': [MOVIE], 'TotalRecordCount': 1}
        if path == '/Items/143/Images':
            return [{'ImageType': 'Primary'}]
        raise AssertionError(path)

    monkeypatch.setattr(PmsConnect, '_get', get)
    backend = PmsConnect()
    server = EmbyObjects(backend)
    item = server.item('143')
    assert item.title == 'Example movie'
    assert item.locations == [MOVIE['Path']]
    part = item.media[0].parts[0]
    assert part.videoStreams()[0].codec == 'hevc'
    assert part.audioStreams()[0].default
    assert part.subtitleStreams()[0].codec == 'srt'
    assert item.genres[0].tag == 'Drama'
    assert item.thumbUrl.endswith('/Items/143/Images/Primary?tag=img123')
    assert item.posters()[0].provider == 'emby'


def test_playback_retains_history_and_integration_fields(app_db, app_config, monkeypatch, tmp_path):
    app_config.CACHE_DIR = str(tmp_path)
    user_id = emby_user_id(NATIVE_USER_ID)
    app_db.action(
        'INSERT INTO users (user_id, username, email) VALUES (?, ?, ?)',
        [user_id, 'example-user', 'example@example.com'],
    )
    play_state = {
        'PositionTicks': 36_000_000_000,
        'PlayMethod': 'DirectStream',
        'MediaSourceId': '143',
        'AudioStreamIndex': 1,
        'SubtitleStreamIndex': -1,
    }
    live = {
        'Id': NATIVE_SESSION_ID,
        'UserId': NATIVE_USER_ID,
        'UserName': 'example-user',
        'Client': 'Emby Web',
        'DeviceName': 'Browser',
        'DeviceId': 'device123',
        'RemoteEndPoint': '[::ffff:192.168.2.10]:8096',
        'PlayState': play_state,
        'NowPlayingItem': {key: value for key, value in MOVIE.items() if key != 'Path'},
    }

    def get(backend, path, **params):
        if path == '/Sessions':
            return [live, {'Id': 'idle'}]
        if path == '/Items':
            assert params['Ids'] == '143'
            return {'Items': [MOVIE]}
        if path == '/Library/VirtualFolders':
            return [FOLDER]
        raise AssertionError(path)

    monkeypatch.setattr(PmsConnect, '_get', get)
    backend = PmsConnect()
    result = backend.get_current_activity()
    assert result['stream_count'] == '1'
    activity, = result['sessions']
    assert activity['session_id'] == NATIVE_SESSION_ID
    assert activity['session_key'].isdigit()
    assert activity['rating_key'] == '143'
    assert activity['section_id'] == '14'
    assert activity['full_title'] == 'Example movie'
    assert activity['directors'] == ['Example director']
    assert activity['guids'] == ['imdb://tt1234567']
    intro, credits = activity['markers']
    assert (intro['type'], intro['start_time_offset'], intro['end_time_offset']) == ('intro', 20000, 40000)
    assert (credits['first'], credits['final'], credits['end_time_offset']) == (True, True, 7200000)
    assert activity['thumb'] == '/Items/143/Images/Primary?tag=img123'
    assert activity['user_id'] == user_id
    assert activity['user'] == 'example-user'
    assert activity['email'] == 'example@example.com'
    assert activity['ip_address'] == '192.168.2.10'
    assert activity['view_offset'] == '3600000'
    assert activity['progress_percent'] == '50'
    assert activity['stream_video_codec'] == 'hevc'
    assert activity['stream_audio_codec'] == 'aac'
    assert activity['transcode_decision'] == 'copy'
    assert activity['subtitles'] == 0
    live_xml = backend.get_sessions(output_format='xml')
    preview = live_xml.getElementsByTagName('Part')[0].getAttribute('preview')
    assert preview == '/Items/143/Images/Thumbnail?PositionTicks=36000000000&MediaSourceId=143'

    play_state.update(IsPaused=True, SubtitleStreamIndex=2, PlayMethod='Transcode')
    live['TranscodingInfo'] = {
        'IsAudioDirect': True,
        'IsVideoDirect': False,
        'VideoCodec': 'h264',
        'Height': 720,
        'Width': 1280,
        'Container': 'ts',
    }
    paused, = backend.get_current_activity(session_key=activity['session_key'])['sessions']
    assert paused['state'] == 'paused'
    assert paused['transcode_decision'] == 'transcode'
    assert paused['stream_video_codec'] == 'h264'
    assert paused['subtitles'] == 1
    assert paused['stream_subtitle_codec'] == 'srt'
    assert backend.get_current_activity(session_key='not-the-session')['sessions'] == []


def test_recent_and_library_items_keep_legacy_shapes(app_db, monkeypatch):
    def get(backend, path, **params):
        if path == '/Library/VirtualFolders':
            return [FOLDER]
        if path == '/Items':
            assert params['IncludeItemTypes'] == 'Movie'
            return {'Items': [MOVIE], 'TotalRecordCount': 11}
        raise AssertionError(path)

    monkeypatch.setattr(PmsConnect, '_get', get)
    backend = PmsConnect()
    library = backend.get_library_children_details(section_id='14', section_type='movie', count='1')
    assert library['library_count'] == '11'
    assert library['children_list'][0]['rating_key'] == '143'

    recent, = backend.get_recently_added_details(count='1', media_type='movie')['recently_added']
    assert recent['section_id'] == '14'
    assert recent['media_type'] == 'movie'
    assert recent['added_at'].isdigit()
    assert recent['labels'] == ['Test tag']


def test_unavailable_server_is_distinguished_from_idle(app_config, monkeypatch):
    backend = PmsConnect()
    monkeypatch.setattr(backend, '_get', lambda *args, **kwargs: None)
    assert backend.get_current_activity() == []
    monkeypatch.setattr(backend, '_get', lambda *args, **kwargs: [])
    assert backend.get_current_activity() == {'stream_count': '0', 'sessions': []}


@pytest.fixture
def tracked_playback(app_db, app_config, monkeypatch, tmp_path):
    app_config.CACHE_DIR = str(tmp_path)
    app_config.PMS_IDENTIFIER = 'emby-server'
    app_config.LOGGING_IGNORE_INTERVAL = 0
    app_db.action('INSERT INTO users (user_id, username) VALUES (?, ?)',
                  [emby_user_id(NATIVE_USER_ID), 'example-user'])
    app_db.action("INSERT INTO library_sections (server_id, section_id, section_name, section_type) "
                  "VALUES ('emby-server', 14, 'Movies', 'movie')")
    queue = Queue()
    monkeypatch.setattr(tautullby, 'NOTIFY_QUEUE', queue)
    clock = [1_800_000_000]
    monkeypatch.setattr(helpers, 'timestamp', lambda: clock[0])
    session = {'Id': NATIVE_SESSION_ID, 'UserId': NATIVE_USER_ID, 'UserName': 'example-user',
               'NowPlayingItem': MOVIE, 'PlayState': {'PlayMethod': 'DirectPlay', 'PositionTicks': 36_000_000_000}}
    sessions = [session]

    def get(client, path, **params):
        return {'/Sessions': sessions, '/Items': {'Items': [MOVIE]},
                '/Library/VirtualFolders': [FOLDER]}[path]

    monkeypatch.setattr(PmsConnect, '_get', get)
    return session, sessions, clock, queue


def test_stale_pause_disappears_and_resumes_the_same_session(tracked_playback, app_db):
    session, sessions, clock, queue = tracked_playback
    activity = PmsConnect()
    monitor = activity_processor.ActivityProcessor()
    activity_pinger.check_active_sessions()
    initial, = monitor.get_sessions()

    clock[0] += 240
    session['PlayState']['IsPaused'] = True
    activity_pinger.check_active_sessions()
    assert activity.get_current_activity()['stream_count'] == '1'

    clock[0] += common.STALE_PAUSE_SECONDS
    # A fresh device timestamp should not revive an unchanged paused position.
    session['LastActivityDate'] = datetime.fromtimestamp(clock[0], timezone.utc).isoformat()
    activity_pinger.check_active_sessions()
    assert activity.get_current_activity() == {'stream_count': '0', 'sessions': []}
    assert monitor.get_sessions() == []
    assert webserve.WebInterface().get_history(grouping=0, include_activity=1)['data'] == []
    assert monitor.get_sessions(include_stale_paused=True)[0]['id'] == initial['id']
    assert [entry['notify_action'] for entry in queue.queue] == ['on_play', 'on_pause']

    # Seeking while paused makes the card current again. Resuming after it
    # expires a second time continues the same history entry.
    session['PlayState']['PositionTicks'] += 10_000_000
    assert activity.get_current_activity()['stream_count'] == '1'
    activity_pinger.check_active_sessions()
    clock[0] += common.STALE_PAUSE_SECONDS
    assert activity.get_current_activity()['stream_count'] == '0'
    session['PlayState']['IsPaused'] = False
    activity_pinger.check_active_sessions()
    resumed, = monitor.get_sessions()
    assert resumed['id'] == initial['id']
    assert resumed['paused_counter'] == 2 * common.STALE_PAUSE_SECONDS
    assert activity.get_current_activity()['stream_count'] == '1'
    assert [entry['notify_action'] for entry in queue.queue] == ['on_play', 'on_pause', 'on_resume']

    sessions.clear()
    activity_pinger.check_active_sessions()
    record, = app_db.select('SELECT started, paused_counter FROM session_history')
    assert record['started'] == initial['started']
    assert record['paused_counter'] == 2 * common.STALE_PAUSE_SECONDS
    assert [entry['notify_action'] for entry in queue.queue][-1] == 'on_stop'


def test_already_stale_emby_pause_stays_hidden_on_first_poll(tracked_playback):
    session, _, clock, queue = tracked_playback
    session['PlayState']['IsPaused'] = True
    session['LastActivityDate'] = datetime.fromtimestamp(clock[0] - 86_400, timezone.utc).isoformat()
    assert PmsConnect().get_current_activity()['stream_count'] == '0'
    activity_pinger.check_active_sessions()
    assert PmsConnect().get_current_activity()['stream_count'] == '0'
    assert queue.empty()

    clock[0] += 10
    session['PlayState']['IsPaused'] = False
    activity_pinger.check_active_sessions()
    resumed, = activity_processor.ActivityProcessor().get_sessions()
    assert resumed['paused_counter'] == 10
    assert [entry['notify_action'] for entry in queue.queue] == ['on_resume']


def test_thumbnail_lookup_uses_the_previous_frame(app_config, monkeypatch):
    backend = PmsConnect()
    frames = [
        {'PositionTicks': 200_000_000, 'ImageTag': 'new'},
        {'PositionTicks': 100_000_000, 'ImageTag': 'old'},
    ]

    def get(path, **params):
        assert path == '/Items/143/ThumbnailSet'
        assert params == {'Width': 400}
        return {'Thumbnails': frames}

    monkeypatch.setattr(backend, '_get', get)
    assert backend._emby_thumbnail_params('143', 175_000_000, 'version-a') == {
        'PositionTicks': 100_000_000,
        'tag': 'old',
        'MediaSourceId': 'version-a',
    }
    assert backend._emby_thumbnail_params('143', 0)['PositionTicks'] == 100_000_000
    frames.clear()
    assert backend._emby_thumbnail_params('143', 0) is None


def test_personal_and_movie_recents_keep_library_scopes_and_pagination(app_db, monkeypatch):
    folders = [
        FOLDER,
        {'ItemId': '15', 'Name': 'Home videos', 'CollectionType': 'homevideos'},
        {'ItemId': '16', 'Name': 'Mixed'},
    ]
    personal_movie = dict(MOVIE, Id='144', DateCreated='2025-07-12T08:30:00Z')
    mixed_video = dict(MOVIE, Id='145', Type='Video', DateCreated='2025-07-13T08:30:00Z')
    mixed_movie = dict(MOVIE, Id='146', DateCreated='2025-07-14T08:30:00Z')

    def get(backend, path, **params):
        if path == '/Library/VirtualFolders':
            return folders
        assert path == '/Items'
        assert params['StartIndex'] == 0
        assert params['Limit'] == 2
        values = {
            ('14', 'Movie'): MOVIE,
            ('15', 'Movie,Video,MusicVideo'): personal_movie,
            ('16', 'Video'): mixed_video,
            ('16', 'Movie'): mixed_movie,
        }
        return {'Items': [values[params['ParentId'], params['IncludeItemTypes']]]}

    monkeypatch.setattr(PmsConnect, '_get', get)
    backend = PmsConnect()
    mixed, personal = backend.get_recently_added_details(count='2', media_type='other_video')['recently_added']
    assert (mixed['rating_key'], mixed['section_id']) == ('145', '16')
    assert (personal['rating_key'], personal['section_id']) == ('144', '15')

    ordinary, = backend.get_recently_added_details(start='1', count='1', media_type='movie')['recently_added']
    assert (ordinary['rating_key'], ordinary['section_id']) == ('143', '14')
