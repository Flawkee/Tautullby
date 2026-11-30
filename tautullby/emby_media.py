# Copyright (C) 2026 Tautullby contributors
# Licensed under the GNU General Public License, version 3 or later.

"""Translate Emby media responses into the monitoring layer's legacy format."""

import hashlib
import ipaddress
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote, urlencode
from xml.etree.ElementTree import Element, SubElement

from tautullby import common, database, helpers
from tautullby.emby_users import emby_user_id


_ITEM_FIELDS = (
    'Path,ParentId,DateCreated,DateModified,SortName,Overview,Taglines,Studios,'
    'Genres,People,Tags,ProviderIds,MediaSources,MediaStreams,Chapters,ChildCount,'
    'RecursiveItemCount'
)
_EMBY_TYPES = {
    'Movie': ('Video', 'movie'),
    'Series': ('Directory', 'show'),
    'Season': ('Directory', 'season'),
    'Episode': ('Video', 'episode'),
    'MusicArtist': ('Directory', 'artist'),
    'MusicAlbum': ('Directory', 'album'),
    'Audio': ('Track', 'track'),
    'AudioBook': ('Track', 'track'),
    'PhotoAlbum': ('Directory', 'photo'),
    'Photo': ('Photo', 'photo'),
    'BoxSet': ('Directory', 'collection'),
    'Playlist': ('Playlist', 'playlist'),
    'Video': ('Video', 'movie'),
    'MusicVideo': ('Video', 'clip'),
    'Trailer': ('Video', 'clip'),
    'TvChannel': ('Video', 'episode'),
    'Program': ('Video', 'episode'),
    'Recording': ('Video', 'episode'),
}
_LIBRARY_TYPES = {
    '1': 'Movie,Video', '2': 'Series', '3': 'Season', '4': 'Episode',
    '8': 'MusicArtist', '9': 'MusicAlbum', '10': 'Audio,AudioBook',
    '12': 'Video,MusicVideo,Trailer', '13': 'Photo', '14': 'PhotoAlbum',
    '15': 'Playlist', '18': 'BoxSet',
}
_LEAF_TYPES = 'Movie,Episode,Audio,AudioBook,Photo,Video,MusicVideo,Trailer,Recording'
_RECENT_TYPES = {
    '1': 'Movie', '2': 'Episode,Series,Season', '8': 'MusicAlbum,MusicArtist'
}
_PERSONAL_VIDEO_COLLECTIONS = ('homevideos', 'musicvideos')
_STREAM_TYPES = {'Video': '1', 'Audio': '2', 'Subtitle': '3'}
_VIDEO_RANGES = {
    'Hdr10': 'HDR10', 'Hdr10Plus': 'HDR10+', 'HyperLogGamma': 'HLG', 'DolbyVision': 'Dolby Vision',
}
_STREAM_FIELDS = {
    'codec': 'Codec', 'bitDepth': 'BitDepth', 'languageCode': 'Language', 'default': 'IsDefault',
    'level': 'Level', 'width': 'Width', 'height': 'Height',
    'chromaSubsampling': 'ChromaSubsampling', 'colorPrimaries': 'ColorPrimaries',
    'colorRange': 'ColorRange', 'colorSpace': 'ColorSpace', 'colorTrc': 'ColorTransfer',
    'refFrames': 'RefFrames', 'profile': 'Profile', 'channels': 'Channels',
    'audioChannelLayout': 'ChannelLayout', 'samplingRate': 'SampleRate',
    'DOVIProfile': 'DvProfile', 'DOVILevel': 'DvLevel',
}

_ITEM_ATTRIBUTES = {
    'title': 'Name', 'originalTitle': 'OriginalTitle', 'titleSort': 'SortName',
    'index': 'IndexNumber', 'parentIndex': 'ParentIndexNumber', 'contentRating': 'OfficialRating',
    'summary': 'Overview', 'rating': 'CriticRating', 'audienceRating': 'CommunityRating',
    'year': 'ProductionYear', 'extraType': 'ExtraType', 'childCount': 'ChildCount',
}


def _attrs(**values):
    return {key: str(int(value) if isinstance(value, bool) else value)
            for key, value in values.items() if value is not None and value != ''}


def _child(node, element, **values):
    return SubElement(node, element, _attrs(**values))


def _id(value):
    return str(value) if value is not None else ''


def _path_id(value):
    return quote(_id(value), safe='')


def _number(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _milliseconds(ticks):
    return _number(ticks) // 10000 if ticks is not None else None


def _kilobits(bits):
    return _number(bits) // 1000 if bits is not None else None


def _epoch(iso_date):
    if not iso_date:
        return None
    try:
        date = datetime.fromisoformat(iso_date.replace('Z', '+00:00'))
        if not date.tzinfo:
            date = date.replace(tzinfo=timezone.utc)
        return int(date.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def _items(payload):
    if isinstance(payload, list):
        return payload
    return (payload.get('Items') or []) if isinstance(payload, dict) else []


def _names(values):
    return [value.get('Name') if isinstance(value, dict) else value for value in values or ()]


def _image(item_id, kind, tag=None):
    if not item_id:
        return None
    path = '/Items/{}/Images/{}'.format(_path_id(item_id), kind)
    return '{}?tag={}'.format(path, _path_id(tag)) if tag else path


def _type(item):
    return _EMBY_TYPES.get(item.get('Type'))


def _resolution(width, height):
    if _number(width) >= 3800 or _number(height) >= 2100:
        return '4k'
    if _number(width) >= 2500 or _number(height) >= 1400:
        return '1440'
    if _number(width) >= 1900 or _number(height) >= 1000:
        return '1080'
    if _number(width) >= 1250 or _number(height) >= 700:
        return '720'
    if height:
        return str(height)
    return None


def _stream(node, stream, decision=None, selected=False):
    stream_type = _STREAM_TYPES.get(stream.get('Type'))
    if not stream_type:
        return
    values = {key: stream.get(field) for key, field in _STREAM_FIELDS.items()}
    title = stream.get('DisplayTitle') or stream.get('Title')
    dynamic_range = _VIDEO_RANGES.get(stream.get('ExtendedVideoType')) or stream.get('VideoRange')
    if dynamic_range not in (None, '', 'SDR'):
        title = ' '.join(filter(None, (title, dynamic_range)))
    subtype = stream.get('ExtendedVideoSubType') or ''
    if subtype.startswith('DoviProfile') and subtype[len('DoviProfile'):].isdigit():
        values['DOVIProfile'] = int(subtype[len('DoviProfile'):]) // 10
    if values['DOVIProfile']:
        title = ' '.join(filter(None, (title, 'Dolby Vision')))
    if stream_type == '1' and stream.get('IsInterlaced') is not None:
        values['scanType'] = 'interlaced' if stream['IsInterlaced'] else 'progressive'
    if stream_type == '3':
        values.update(
            forced=stream.get('IsForced'),
            location='external' if stream.get('IsExternal') else 'embedded',
            key='external' if stream.get('IsExternal') else None,
            format=stream.get('Codec'),
        )
    _child(node, 'Stream', **values, id=stream.get('Index'), streamType=stream_type,
           decision=decision, selected=selected, bitrate=_kilobits(stream.get('BitRate')),
           frameRate=stream.get('AverageFrameRate') or stream.get('RealFrameRate'),
           language=stream.get('DisplayLanguage') or stream.get('Language'), extendedDisplayTitle=title,
           DOVIPresent=bool(values['DOVIProfile']) or dynamic_range == 'Dolby Vision')


def _streams_for_source(source, item):
    return source.get('MediaStreams') or item.get('MediaStreams') or []


def _source_bitrate(source, item):
    return source.get('Bitrate') or item.get('Bitrate') or sum(
        _number(stream.get('BitRate')) for stream in _streams_for_source(source, item)
    ) or None


def _markers(node, item):
    chapters = item.get('Chapters') or next(
        (source['Chapters'] for source in item.get('MediaSources') or () if source.get('Chapters')), [],
    )
    markers = sorted(
        (_number(chapter['StartPositionTicks']), chapter.get('MarkerType'))
        for chapter in chapters
        if chapter.get('MarkerType') in ('IntroStart', 'IntroEnd', 'CreditsStart')
        and chapter.get('StartPositionTicks') is not None
    )
    intro_start = None
    credits = [offset for offset, marker in markers if marker == 'CreditsStart']
    for index, (offset, marker) in enumerate(markers, start=1):
        if marker == 'IntroStart':
            intro_start = offset
        elif marker == 'IntroEnd' and intro_start is not None and offset > intro_start:
            _child(node, 'Marker', id=index, type='intro',
                   startTimeOffset=_milliseconds(intro_start), endTimeOffset=_milliseconds(offset))
            intro_start = None
        elif marker == 'CreditsStart':
            end = next((start for start in credits if start > offset), _number(item.get('RunTimeTicks')))
            _child(node, 'Marker', id=index, type='credits', final=offset == credits[-1],
                   startTimeOffset=_milliseconds(offset), endTimeOffset=_milliseconds(max(offset, end)))


def _thumbnail_path(item, source, play_state):
    if play_state is None or _type(item)[0] != 'Video' or item.get('Type') in ('TvChannel', 'Program'):
        return None
    position_ticks = play_state.get('PositionTicks')
    if position_ticks is None:
        return None
    params = {'PositionTicks': max(_number(position_ticks), 0)}
    media_source_id = play_state.get('MediaSourceId') or source.get('Id')
    if media_source_id:
        params['MediaSourceId'] = media_source_id
    return '{}?{}'.format(_image(item['Id'], 'Thumbnail'), urlencode(params))


def _media(node, source, item, play_state=None, transcode=None):
    streams = _streams_for_source(source, item)
    selections = {}
    for stream_type in _STREAM_TYPES:
        options = [stream for stream in streams if stream.get('Type') == stream_type]
        index_key = stream_type + 'StreamIndex'
        index = (play_state or {}).get(index_key)
        if index is not None:
            selected_stream = next((stream for stream in options if stream.get('Index') == index), {})
        elif stream_type == 'Subtitle':
            default_index = source.get('DefaultSubtitleStreamIndex')
            selected_stream = next((stream for stream in options
                                    if default_index is not None and stream.get('Index') == default_index), {})
        else:
            selected_stream = next((stream for stream in options if stream.get('IsDefault')),
                                   options[0] if options else {})
        selections[stream_type] = selected_stream

    video = selections['Video']
    audio = selections['Audio']
    source_id = source.get('Id') or item.get('Id')
    method = (play_state or {}).get('PlayMethod')
    decision = {'DirectPlay': 'directplay', 'DirectStream': 'copy', 'Transcode': 'transcode'}.get(method)
    transcode = transcode or {}
    output_height = transcode.get('Height') or video.get('Height') or item.get('Height')
    output_width = transcode.get('Width') or video.get('Width') or item.get('Width')
    container = transcode.get('Container') or source.get('Container') or item.get('Container')
    media = _child(
        node, 'Media', id=source_id, title=source.get('Name'), container=container,
        bitrate=_kilobits(transcode.get('Bitrate') or _source_bitrate(source, item)),
        height=output_height, width=output_width, videoResolution=_resolution(output_width, output_height),
        videoFrameRate=transcode.get('Framerate') or video.get('AverageFrameRate') or video.get('RealFrameRate'),
        aspectRatio=video.get('AspectRatio'), videoCodec=transcode.get('VideoCodec') or video.get('Codec'),
        videoProfile=video.get('Profile'), audioCodec=transcode.get('AudioCodec') or audio.get('Codec'),
        audioChannels=transcode.get('AudioChannels') or audio.get('Channels'), audioProfile=audio.get('Profile'),
        duration=_milliseconds(source.get('RunTimeTicks') or item.get('RunTimeTicks')),
        selected=play_state is not None, uuid=source.get('LiveStreamId'),
    )
    part = _child(media, 'Part', id=source_id, file=source.get('Path') or item.get('Path'),
                  size=source.get('Size'), container=container, decision=decision,
                  selected=play_state is not None, preview=_thumbnail_path(item, source, play_state))

    for stream in streams:
        stream_type = stream.get('Type')
        selected = stream is selections.get(stream_type)
        if play_state is not None and stream_type == 'Subtitle' and not selected:
            continue
        stream_decision = None
        if play_state is not None and stream_type in ('Video', 'Audio'):
            if transcode:
                stream_decision = 'copy' if transcode.get('Is' + stream_type + 'Direct') else 'transcode'
            elif method == 'DirectStream':
                stream_decision = 'copy'
            elif method == 'Transcode':
                stream_decision = 'transcode'
            else:
                stream_decision = 'direct play'
        if transcode and selected and stream_type in ('Video', 'Audio'):
            fields = dict(stream, Codec=transcode.get(stream_type + 'Codec') or stream.get('Codec'),
                          BitRate=transcode.get(stream_type + 'Bitrate') or stream.get('BitRate'))
            if stream_type == 'Video':
                fields.update(Width=output_width, Height=output_height)
            elif transcode.get('AudioChannels'):
                fields['Channels'] = transcode['AudioChannels']
        else:
            fields = stream
        _stream(part, fields, decision=stream_decision, selected=selected)


def _item(node, item, section=None, include_media=True):
    item_type = _type(item)
    if not item_type or not item.get('Id'):
        return
    tag, media_type = item_type
    item_id = _id(item['Id'])
    item_type = item.get('Type')
    album_artists = item.get('AlbumArtists') or item.get('ArtistItems') or []
    artist = album_artists[0] if album_artists else {}
    artist_name = artist.get('Name') or item.get('AlbumArtist')
    artists = item.get('Artists') or []
    user_data = item.get('UserData') or {}
    parent = grandparent = parent_title = grandparent_title = None
    parent_tag = grandparent_tag = None
    if item_type == 'Episode':
        parent, grandparent = item.get('SeasonId'), item.get('SeriesId')
        parent_title, grandparent_title = item.get('SeasonName'), item.get('SeriesName')
        parent_tag, grandparent_tag = None, item.get('SeriesPrimaryImageTag')
    elif item_type == 'Season':
        parent, parent_title = item.get('SeriesId'), item.get('SeriesName')
        parent_tag = item.get('SeriesPrimaryImageTag')
    elif item_type == 'Audio':
        parent, grandparent = item.get('AlbumId'), artist.get('Id')
        parent_title, grandparent_title = item.get('Album'), artist_name
        parent_tag = item.get('AlbumPrimaryImageTag')
    elif item_type == 'MusicAlbum':
        parent, parent_title = artist.get('Id'), artist_name

    image_tags = item.get('ImageTags') or {}
    backdrop_tags = item.get('BackdropImageTags') or []
    parent_backdrop_tags = item.get('ParentBackdropImageTags') or []
    if backdrop_tags:
        art = _image(item_id, 'Backdrop', backdrop_tags[0])
    elif parent_backdrop_tags:
        art = _image(item.get('ParentBackdropItemId'), 'Backdrop', parent_backdrop_tags[0])
    else:
        art = None
    thumb = _image(item_id, 'Primary', image_tags.get('Primary')) if image_tags.get('Primary') else None
    section = section or {}
    attributes = {key: item.get(field) for key, field in _ITEM_ATTRIBUTES.items()}
    if item_type == 'Audio' and artists and not attributes['originalTitle']:
        attributes['originalTitle'] = artists[0]
    if attributes['rating'] is not None:
        attributes['rating'] /= 10
    taglines = item.get('Taglines') or []
    studios = _names(item.get('Studios'))
    leaf_count = item.get('RecursiveItemCount')
    if leaf_count is None:
        leaf_count = item.get('ChildCount')
    result = _child(
        node, tag, **attributes, type=media_type, ratingKey=item_id,
        key='/library/metadata/' + item_id, parentRatingKey=parent, grandparentRatingKey=grandparent,
        parentTitle=parent_title, grandparentTitle=grandparent_title,
        guid='emby://{}/{}'.format(media_type, item_id),
        librarySectionID=section.get('ItemId') or section.get('Id'), librarySectionTitle=section.get('Name'),
        thumb=thumb, parentThumb=_image(parent, 'Primary', parent_tag),
        grandparentThumb=_image(grandparent, 'Primary', grandparent_tag),
        art=art, banner=_image(item_id, 'Banner', image_tags['Banner']) if image_tags.get('Banner') else None,
        logo=_image(item_id, 'Logo', image_tags['Logo']) if image_tags.get('Logo') else None,
        squareArt=_image(item_id, 'Thumb', image_tags['Thumb']) if image_tags.get('Thumb') else None,
        composite=thumb if tag == 'Playlist' else None,
        playlistType=('audio' if item.get('MediaType') == 'Audio' else 'video') if tag == 'Playlist' else None,
        duration=_milliseconds(item.get('RunTimeTicks')), studio=studios[0] if studios else None,
        tagline=taglines[0] if taglines else None, userRating=user_data.get('Rating'),
        addedAt=_epoch(item.get('DateCreated')), updatedAt=_epoch(item.get('DateModified')),
        lastViewedAt=_epoch(user_data.get('LastPlayedDate')),
        originallyAvailableAt=(item.get('PremiereDate') or '')[:10],
        leafCount=leaf_count, live=item_type in ('TvChannel', 'Program'),
        sourceTitle=item.get('ChannelName'), sourceIcon=_image(item.get('ChannelId'), 'Primary'),
    )
    roles = {'Actor': 'Role', 'GuestStar': 'Role', 'Director': 'Director', 'Writer': 'Writer'}
    for person in item.get('People') or ():
        role = roles.get(person.get('Type'))
        if role and person.get('Name'):
            _child(result, role, tag=person['Name'])
    for element, values in (('Genre', item.get('Genres')), ('Label', item.get('Tags')),
                            ('Collection', item.get('Collections'))):
        for name in filter(None, _names(values)):
            _child(result, element, tag=name)
    for provider, provider_id in (item.get('ProviderIds') or {}).items():
        if provider_id:
            _child(result, 'Guid', id='{}://{}'.format(provider.lower(), provider_id))
    if include_media:
        _markers(result, item)
        sources = item.get('MediaSources') or ([{}] if item.get('MediaStreams') or item.get('Path') else [])
        for source in sources:
            _media(result, source, item)
    return result


def _address(endpoint):
    if not endpoint:
        return '', False
    address = endpoint[1:].split(']', 1)[0] if endpoint.startswith('[') else endpoint
    if address.count(':') == 1:
        address = address.split(':', 1)[0]
    try:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return str(ip), ip.is_private or ip.is_loopback
    except ValueError:
        return address, False


def _path_in_root(path, root):
    windows_path = '\\' in root or (len(root) >= 2 and root[1] == ':')
    if windows_path:
        path = path.replace('\\', '/').casefold()
        root = root.replace('\\', '/').casefold()
    root = root.rstrip('/')
    return path == root or path.startswith(root + '/')


def _session_key(session_id):
    # The public key is numeric and fits exactly in a JavaScript number.
    digest = hashlib.sha256(str(session_id).encode('utf-8')).digest()
    return int.from_bytes(digest[:6], 'big') + 1


def _stream_source(item, play_state):
    explicit_source = play_state.get('MediaSource') or {}
    if explicit_source:
        return explicit_source
    source_id = play_state.get('MediaSourceId')
    sources = item.get('MediaSources') or []
    source = next((source for source in sources if source.get('Id') == source_id), None)
    if source:
        return source
    if sources and not source_id:
        return sources[0]
    return {'Id': source_id}


def _transcoding(node, transcode, play_state):
    if not transcode:
        return
    decode = transcode.get('VideoDecoderHwAccel') if transcode.get('VideoDecoderIsHardware') else None
    encode = transcode.get('VideoEncoderHwAccel') if transcode.get('VideoEncoderIsHardware') else None
    _child(
        node, 'TranscodeSession', key=play_state.get('PlaySessionId'),
        audioCodec=transcode.get('AudioCodec'), videoCodec=transcode.get('VideoCodec'),
        audioChannels=transcode.get('AudioChannels'), width=transcode.get('Width'), height=transcode.get('Height'),
        container=transcode.get('Container'), protocol=transcode.get('SubProtocol'),
        audioDecision='copy' if transcode.get('IsAudioDirect') else 'transcode',
        videoDecision='copy' if transcode.get('IsVideoDirect') else 'transcode',
        progress=transcode.get('CompletionPercentage'),
        minOffsetAvailable=_milliseconds(transcode.get('TranscodingStartPositionTicks')),
        maxOffsetAvailable=_milliseconds(transcode.get('TranscodingPositionTicks')),
        throttled=bool(transcode.get('CurrentThrottle')),
        transcodeHwRequested=bool(decode or encode), transcodeHwFullPipeline=bool(decode and encode),
        transcodeHwDecoding=decode, transcodeHwDecodingTitle=transcode.get('VideoDecoder') if decode else None,
        transcodeHwEncoding=encode, transcodeHwEncodingTitle=transcode.get('VideoEncoder') if encode else None,
    )


class EmbyMediaMixin:
    """Feed the existing item, activity, history, and notification parsers."""

    def _emby_library_map(self):
        if not hasattr(self, '_media_libraries'):
            self._media_libraries = {
                _id(folder.get('ItemId') or folder.get('Id')): folder
                for folder in self._libraries() or ()
                if folder.get('ItemId') or folder.get('Id')
            }
        return self._media_libraries

    def _emby_section(self, item, section_id=None):
        libraries = self._emby_library_map()
        if section_id:
            return libraries.get(_id(section_id), {'ItemId': section_id})
        for key in ('LibraryId', 'ParentId', 'Id'):
            if _id(item.get(key)) in libraries:
                return libraries[_id(item[key])]

        # Emby's media paths use its host's path conventions.
        path = item.get('Path')
        if path:
            matches = [
                (len(root), library)
                for library in libraries.values()
                for root in library.get('Locations') or ()
                if root and _path_in_root(path, root)
            ]
            if matches:
                return max(matches, key=lambda entry: entry[0])[1]

        ancestor_id = item.get('SeriesId') or item.get('AlbumId') or item.get('Id')
        if not libraries or not ancestor_id:
            return {}
        if not hasattr(self, '_media_sections'):
            self._media_sections = {}
        ancestor_id = _id(ancestor_id)
        if ancestor_id not in self._media_sections:
            ancestors = self._get('/Items/{}/Ancestors'.format(_path_id(ancestor_id)))
            self._media_sections[ancestor_id] = next(
                (libraries[_id(ancestor['Id'])]
                 for ancestor in _items(ancestors) if _id(ancestor.get('Id')) in libraries), {},
            )
        return self._media_sections[ancestor_id]

    def _emby_query(self, path='/Items', **params):
        return self._get(path, Fields=_ITEM_FIELDS, **params)

    def _emby_thumbnail_params(self, item_id, position_ticks, media_source_id=None, width=400):
        """Resolve the thumbnail lazily so playback polling has no image requests."""
        response = self._get('/Items/{}/ThumbnailSet'.format(_path_id(item_id)), Width=width)
        if not isinstance(response, dict):
            return None
        frames = [
            frame for frame in response.get('Thumbnails') or ()
            if str(frame.get('PositionTicks', '')).isdigit()
        ]
        if not frames:
            return None
        position_ticks = _number(position_ticks)

        def distance(frame):
            offset = int(frame['PositionTicks']) - position_ticks
            return offset > 0, abs(offset)

        frame = min(frames, key=distance)
        params = {'PositionTicks': int(frame['PositionTicks'])}
        if frame.get('ImageTag'):
            params['tag'] = frame['ImageTag']
        if media_source_id:
            params['MediaSourceId'] = media_source_id
        return params

    def _emby_find_items(self, ids):
        return self._emby_query(Ids=','.join(ids), Recursive='true') if ids else None

    def _emby_item_document(self, payload, output_format, section_id=None, title=None):
        if payload is None:
            return None
        items = [item for item in _items(payload) if _type(item) and item.get('Id')]
        total = payload.get('TotalRecordCount') if isinstance(payload, dict) else len(items)
        root = Element('MediaContainer', _attrs(size=len(items), totalSize=total, title2=title))
        first_section = self._emby_section(items[0], section_id) if items else self._emby_section({}, section_id)
        root.attrib.update(_attrs(librarySectionID=first_section.get('ItemId') or first_section.get('Id'),
                                  librarySectionTitle=first_section.get('Name')))
        for item in items:
            section = self._emby_section(item, section_id)
            _item(root, item, section)
        return self._format(root, output_format)

    def get_metadata(self, rating_key='', output_format=''):
        ids = [value.strip() for value in str(rating_key).split(',') if value.strip()]
        payload = self._emby_find_items(ids)
        # Some clients report live or remote media outside the library catalogue.
        playing = getattr(self, '_emby_playing_items', {})
        if playing:
            items_by_id = {_id(item.get('Id')): item for item in _items(payload)}
            for item_id in ids:
                if item_id in playing:
                    items_by_id[item_id] = {**playing[item_id], **items_by_id.get(item_id, {})}
            if items_by_id:
                payload = [items_by_id[item_id] for item_id in ids if item_id in items_by_id]
        return self._emby_item_document(payload, output_format)

    def get_epg_metadata(self, epg_key='', output_format=''):
        item_id = unquote(epg_key).rsplit('/', 1)[-1]
        if not item_id:
            return None
        programme = self._get('/LiveTv/Programs/{}'.format(_path_id(item_id)))
        return self._emby_item_document([programme] if programme and programme.get('Id') else None,
                                        output_format)

    def _emby_children(self, rating_key, output_format, recursive=False, types=None, playlist=False):
        if not rating_key:
            return None
        parent = _items(self._emby_find_items([_id(rating_key)]))
        parent = parent[0] if parent else {}
        section = self._emby_section(parent)
        section_id = section.get('ItemId') or section.get('Id')
        if playlist:
            payload = self._emby_query('/Playlists/{}/Items'.format(_path_id(rating_key)))
        elif parent.get('Type') == 'MusicArtist':
            payload = self._emby_query(
                ArtistIds=rating_key, IncludeItemTypes=types or 'MusicAlbum', Recursive='true',
            )
        else:
            payload = self._emby_query(ParentId=rating_key, Recursive='true' if recursive else 'false',
                                       IncludeItemTypes=types)
        return self._emby_item_document(payload, output_format, section_id, parent.get('Name'))

    def get_metadata_children(self, rating_key='', collection=False, output_format=''):
        return self._emby_children(rating_key, output_format)

    def get_metadata_grandchildren(self, rating_key='', output_format=''):
        return self._emby_children(rating_key, output_format, recursive=True, types=_LEAF_TYPES)

    def get_childrens_list(self, rating_key='', output_format=''):
        return self.get_metadata_grandchildren(rating_key, output_format)

    def get_playlist_items(self, rating_key='', output_format=''):
        return self._emby_children(rating_key, output_format, playlist=True)

    def _section_collections(self, section_id, label_key=None):
        # Emby stores box sets in their own virtual folder. The existing
        # section endpoint includes sets with at least one item in that section.
        if not hasattr(self, '_collection_sections'):
            self._collection_sections = {}
        key = (str(section_id), label_key)
        if key not in self._collection_sections:
            payload = self._emby_query(IncludeItemTypes='BoxSet', Recursive='true',
                                       SortBy='SortName', Tags=label_key)
            if payload is None:
                return None
            collections = []
            for item in _items(payload):
                members = self._get('/Items', ParentId=item['Id'], Fields='Path,ParentId',
                                    Recursive='false', GroupItemsIntoCollections='false')
                if any(str(self._emby_section(member).get('ItemId')) == str(section_id)
                       for member in _items(members)):
                    collections.append(item)
            self._collection_sections[key] = collections
        return self._collection_sections[key]

    def get_library_list(self, section_id='', list_type='all', start=0, count=0, sort_type='',
                         label_key='', output_format=''):
        folder_type = self._emby_library_map().get(_id(section_id), {}).get('CollectionType')
        if list_type == 'collections' and section_id and folder_type != 'boxsets':
            sets = self._section_collections(section_id, unquote(label_key) if label_key else None)
            if sets is None:
                return None
            offset, limit = max(0, _number(start)), max(0, _number(count))
            payload = {'Items': sets[offset:offset + limit] if limit else sets[offset:],
                       'TotalRecordCount': len(sets)}
            return self._emby_item_document(payload, output_format, section_id)

        # Current callers use the legacy selector to request media or artist types.
        selectors = parse_qs(sort_type.lstrip('&?'))
        selector = selectors.get('type', [''])[0]
        artist_id = selectors.get('artist.id', [None])[0]
        types = 'BoxSet' if list_type == 'collections' else _LIBRARY_TYPES.get(selector)
        if list_type == 'playlists':
            types = 'Playlist'
        # A video belongs to either the home-video movie view or the clips view.
        if selector == '12':
            types = 'Video,MusicVideo,Trailer'
        if selector == '1' and folder_type not in ('homevideos', 'musicvideos'):
            types = 'Movie'
        endpoint = '/Artists/AlbumArtists' if selector == '8' and list_type == 'all' else '/Items'
        payload = self._emby_query(
            endpoint,
            ParentId=section_id or None, Recursive='true' if types or artist_id else 'false',
            IncludeItemTypes=types, ArtistIds=artist_id, Tags=unquote(label_key) if label_key else None,
            StartIndex=start, Limit=count, SortBy='SortName', GroupItemsIntoCollections='false',
        )
        return self._emby_item_document(payload, output_format, section_id)

    def get_library_labels(self, section_id='', output_format=''):
        payload = self._get('/Tags', ParentId=section_id or None, Recursive='true')
        if payload is None:
            return None
        tags = _items(payload)
        root = Element('MediaContainer', _attrs(size=len(tags)))
        for tag in tags:
            if tag.get('Name'):
                _child(root, 'Directory', key=quote(tag['Name'], safe=''), title=tag['Name'])
        return self._format(root, output_format)

    def _emby_recent_payload(self, start, count, section_id=None, types=None):
        return self._emby_query(
            ParentId=section_id, Recursive='true', SortBy='DateCreated', SortOrder='Descending',
            IncludeItemTypes=types or ','.join(_EMBY_TYPES), StartIndex=start, Limit=count,
            GroupItemsIntoCollections='false',
        )

    def _emby_recent(self, start, count, output_format, section_id=None, types=None):
        payload = self._emby_recent_payload(start, count, section_id, types)
        return self._emby_item_document(payload, output_format, section_id)

    def _emby_combined_recents(self, libraries, start, count, output_format):
        offset, limit = max(_number(start), 0), max(_number(count), 0)
        items = {}
        if limit:
            for section_id, types in libraries:
                payload = self._emby_recent_payload(0, offset + limit, section_id, types)
                if payload is None:
                    return None
                for item in _items(payload):
                    if item.get('Id'):
                        items.setdefault(_id(item['Id']), dict(item, LibraryId=section_id))
        ordered = sorted(items.values(), key=lambda item: _epoch(item.get('DateCreated')) or 0, reverse=True)
        return self._emby_item_document(ordered[offset:offset + limit], output_format)

    def get_recently_added(self, start='0', count='0', output_format=''):
        return self._emby_recent(start, count, output_format)

    def get_library_recently_added(self, section_id='', start='0', count='0', output_format=''):
        return self._emby_recent(start, count, output_format, section_id)

    def get_hub_recently_added(self, start='0', count='0', media_type='', other_video=False, output_format=''):
        if other_video or media_type == '1':
            libraries = {
                section_id: folder.get('CollectionType') or 'mixed'
                for section_id, folder in self._emby_library_map().items()
            }
            if other_video:
                searches = [
                    (section_id, 'Movie,Video,MusicVideo' if collection in _PERSONAL_VIDEO_COLLECTIONS else 'Video')
                    for section_id, collection in libraries.items()
                    if collection in _PERSONAL_VIDEO_COLLECTIONS or collection == 'mixed'
                ]
                return self._emby_combined_recents(searches, start, count, output_format)
            if any(collection in _PERSONAL_VIDEO_COLLECTIONS for collection in libraries.values()):
                searches = [
                    (section_id, 'Movie') for section_id, collection in libraries.items()
                    if collection in ('movies', 'mixed')
                ]
                return self._emby_combined_recents(searches, start, count, output_format)
        return self._emby_recent(start, count, output_format, types=_RECENT_TYPES.get(media_type))

    def _emby_hubs(self, payload, output_format, prefix):
        if payload is None:
            return None
        hubs = {}
        root = Element('MediaContainer')
        for item in _items(payload):
            item_type = _type(item)
            if not item_type:
                continue
            media_type = item_type[1]
            if media_type not in hubs:
                hubs[media_type] = _child(root, 'Hub', type=media_type, hubIdentifier=prefix + '.' + media_type)
            _item(hubs[media_type], item, include_media=False)
        for hub in hubs.values():
            hub.set('size', str(len(hub)))
        root.set('size', str(len(root)))
        return self._format(root, output_format)

    def get_search(self, query='', limit='', output_format=''):
        types = 'Movie,Series,Season,Episode,MusicArtist,MusicAlbum,Audio,BoxSet,Video'
        payload = self._emby_query(
            SearchTerm=query, Limit=limit or None, Recursive='true', IncludeItemTypes=types,
            GroupItemsIntoCollections='false',
        )
        return self._emby_hubs(payload, output_format, 'search')

    def get_children_list_related(self, rating_key='', output_format=''):
        if not rating_key:
            return None
        payload = self._emby_query('/Items/{}/Similar'.format(_path_id(rating_key)))
        if payload is None:
            # Some Emby versions require a playback user on Similar requests.
            # Server-key clients can still browse library titles with shared genres.
            source = next(iter(_items(self._emby_find_items([_id(rating_key)]))), {})
            genres = '|'.join(_names(source.get('Genres')))
            if genres and source.get('Type'):
                payload = self._emby_query(Genres=genres, IncludeItemTypes=source['Type'],
                                           ExcludeItemIds=rating_key, Recursive='true', Limit=20)
            else:
                payload = {'Items': []} if source else None
        if isinstance(payload, dict):
            payload = dict(payload, Items=[item for item in _items(payload)
                                          if _id(item.get('Id')) != _id(rating_key)])
        return self._emby_hubs(payload, output_format, 'collection.related')

    def get_sessions(self, output_format='', include_stale_paused=False):
        sessions = self._get('/Sessions')
        if not isinstance(sessions, list):
            return None
        self._emby_playing_items = {}
        root = Element('MediaContainer')
        tracked = None
        pause_cutoff = helpers.timestamp() - common.STALE_PAUSE_SECONDS
        for session in sessions:
            item = session.get('NowPlayingItem') or {}
            native_session_id = session.get('Id')
            if not native_session_id or not _type(item) or not item.get('Id'):
                continue
            if item.get('ExtraType') in ('ThemeSong', 'ThemeVideo'):
                continue

            state = session.get('PlayState') or {}
            playback_state = 'paused' if state.get('IsPaused') else 'playing'
            if state.get('IsBuffering'):
                playback_state = 'buffering'
            session_key = _session_key(native_session_id)
            offset = _milliseconds(state.get('PositionTicks'))
            last_activity = _epoch(session.get('LastActivityDate')) if playback_state == 'paused' else None
            if playback_state == 'paused' and not include_stale_paused:
                if tracked is None:
                    rows = database.MonitorDatabase().select(
                        'SELECT session_key, rating_key, state, view_offset, last_paused FROM sessions')
                    tracked = {(str(row['session_key']), str(row['rating_key'])): row for row in rows}
                previous = tracked.get((str(session_key), _id(item['Id'])))
                if previous and (previous['state'] != 'paused' or _number(previous['view_offset']) != _number(offset)):
                    last_activity = None
                elif previous and previous['last_paused']:
                    # General device activity can advance while playback is still paused.
                    last_activity = previous['last_paused']
                if last_activity and 0 < last_activity <= pause_cutoff:
                    continue

            self._emby_playing_items[_id(item['Id'])] = item
            video = _item(root, item, include_media=False)
            video.attrib.update(_attrs(
                sessionKey=session_key, viewOffset=offset,
            ))
            mapped_user = emby_user_id(session.get('UserId'))
            _child(video, 'User', id=mapped_user, title=session.get('UserName'))
            address, local = _address(session.get('RemoteEndPoint'))
            platform = session.get('DeviceType') or session.get('Client')
            protocol = session.get('Protocol')
            _child(video, 'Player', state=playback_state, title=session.get('DeviceName'),
                   product=session.get('Client'), version=session.get('ApplicationVersion'),
                   device=session.get('DeviceName'), platform=platform, machineIdentifier=session.get('DeviceId'),
                   address=address, local=local, relayed=False,
                   secure=protocol.lower() in ('https', 'wss') if protocol else None)
            source = _stream_source(item, state)
            transcode = session.get('TranscodingInfo') or {}
            bandwidth = transcode.get('Bitrate') or _source_bitrate(source, item)
            _child(video, 'Session', id=native_session_id, location='lan' if local else 'wan',
                   bandwidth=_kilobits(bandwidth), canTerminate=session.get('SupportsRemoteControl'),
                   lastActivityAt=last_activity if include_stale_paused else None)
            _media(video, source, item, state, transcode)
            _transcoding(video, transcode, state)
        root.set('size', str(len(root)))
        return self._format(root, output_format)
