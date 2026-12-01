# -*- coding: utf-8 -*-

"""Adapt Emby users and access policy to the existing users schema."""

from hashlib import sha256
import re
from urllib.parse import quote
from uuid import UUID


_EMBY_ID_BASE = 1 << 52
_EMAIL = re.compile(r"[^@<>\s]+@[^@<>\s]+\.[^@<>\s]+")


def emby_user_id(native_id):
    """Keep Emby's UUID identity stable across refreshes and JSON number round trips."""
    if not native_id:
        return 0
    try:
        identity = UUID(str(native_id)).bytes
    except ValueError:
        identity = str(native_id).strip().casefold().encode('utf-8')
    digest = int.from_bytes(sha256(identity).digest()[:8], 'big')
    return _EMBY_ID_BASE | (digest % _EMBY_ID_BASE)


def is_emby_user_id(user_id):
    return str(user_id).isdigit() and _EMBY_ID_BASE <= int(user_id) < _EMBY_ID_BASE * 2


def emby_connect_email(user):
    """Return an address only when the linked account actually exposes one."""
    if not user.get('ConnectLinkType') and not user.get('ConnectUserId'):
        return ''
    for field in ('ConnectEmail', 'Email', 'ConnectUserName'):
        value = str(user.get(field) or '').strip()
        if _EMAIL.fullmatch(value):
            return value
    return ''


def _items(result):
    if isinstance(result, dict):
        return result.get('Items') or []
    return result or []


class EmbyUsers:
    def get_full_users_list(self):
        result = self._get('/Users/Query')
        if result is None:
            result = self._get('/Users')
        if result is None:
            return None

        folders = self._get('/Library/VirtualFolders/Query')
        if folders is None:
            folders = self._get('/Library/VirtualFolders')
        folder_ids = {}
        for folder in _items(folders):
            section_id = folder.get('ItemId') or folder.get('Id')
            if section_id:
                for key in ('ItemId', 'Id', 'Guid'):
                    if folder.get(key):
                        folder_ids[str(folder[key]).casefold()] = str(section_id)

        users = []
        for user in _items(result):
            native_id = user.get('Id')
            if not native_id or not user.get('Name'):
                continue
            policy = user.get('Policy') or {}
            if policy.get('EnableAllFolders'):
                shared_libraries = list(dict.fromkeys(folder_ids.values()))
            else:
                shared_libraries = list(dict.fromkeys(
                    folder_ids[str(folder_id).casefold()]
                    for folder_id in policy.get('EnabledFolders') or ()
                    if str(folder_id).casefold() in folder_ids
                ))
            is_restricted = (
                not policy.get('EnableAllFolders')
                or bool(policy.get('MaxParentalRating'))
                or any(policy.get(key) for key in (
                    'BlockedTags', 'IncludeTags', 'BlockUnratedItems', 'ExcludedSubFolders',
                ))
            )
            users.append({
                'user_id': str(emby_user_id(native_id)),
                'emby_native_id': str(native_id).strip().casefold(),
                'username': user['Name'],
                'connect_account_id': (str(user['ConnectUserId']).strip().casefold()
                                       if user.get('ConnectLinkType') and user.get('ConnectUserId') else None),
                'title': user['Name'],
                'thumb': ('/Users/' + quote(str(native_id), safe='') + '/Images/Primary'
                          if user.get('PrimaryImageTag') else ''),
                'email': emby_connect_email(user),
                'is_active': int(not policy.get('IsDisabled')),
                'is_admin': int(bool(policy.get('IsAdministrator'))),
                'is_home_user': int(not bool(user.get('ConnectLinkType'))),
                'is_allow_sync': int(bool(policy.get('EnableContentDownloading'))),
                'is_restricted': int(is_restricted),
                'filter_all': '',
                'filter_movies': '',
                'filter_tv': '',
                'filter_music': '',
                'filter_photos': '',
                'shared_libraries': shared_libraries,
            })
        return users

    def authenticate_user(self, username, password):
        if not username or password is None:
            return None

        response = self.request(
            '/Users/AuthenticateByName',
            method='POST',
            data={'Username': username, 'Pw': password},
            token='',
        )
        if response is None or not response.ok:
            return None

        try:
            data = response.json()
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        return self._identity(data.get('User') or {}, data.get('AccessToken'))

    @staticmethod
    def _identity(user, user_token):
        policy = user.get('Policy') or {}
        if not user.get('Id') or not user.get('Name') or policy.get('IsDisabled') or not user_token:
            return None
        return {
            'user_id': str(emby_user_id(user['Id'])),
            'username': user['Name'],
            'native_id': user['Id'],
            'is_admin': bool(policy.get('IsAdministrator')),
            'server_token': user_token,
        }

    def get_accessible_item_keys(self, native_id, rating_keys, token):
        if not native_id or not rating_keys or not token:
            return set()
        path = f"/Users/{quote(str(native_id), safe='')}/Items"
        params = {
            'Ids': ','.join(rating_keys),
            'Recursive': 'true',
            'EnableTotalRecordCount': 'false',
            'Limit': len(rating_keys),
        }
        response = self.request(path, params=params, token=token)
        if response is None or not response.ok:
            return set()
        try:
            return {str(item['Id']) for item in _items(response.json()) if item.get('Id')}
        except ValueError:
            return set()
