from types import SimpleNamespace

import pytest

from tautullby import newsletter_delivery, newsletters, webauth, webserve
from tautullby.emby_users import EmbyUsers, emby_connect_email, emby_user_id
from tautullby.users import Users


USER = '75a48793-f340-4c5b-bcab-53e42aa2b76e'


def test_emby_user_ids_fit_integers_shared_by_api_database_and_browser():
    public_id = emby_user_id(USER)
    assert public_id == emby_user_id(USER.upper().replace('-', ''))
    assert public_id == int(float(public_id))
    assert public_id != emby_user_id('e6815b68-833b-4ac6-8dbb-5620e6cb2d3d')
    assert emby_user_id(None) == 0


def test_connect_email_requires_a_link_and_address():
    assert emby_connect_email({'ConnectUserName': 'viewer@example.org'}) == ''
    assert emby_connect_email({'ConnectLinkType': 'LinkedUser', 'ConnectUserName': 'viewer'}) == ''
    assert emby_connect_email({
        'ConnectLinkType': 'LinkedUser', 'ConnectUserName': 'viewer@example.org',
    }) == 'viewer@example.org'


def test_emby_user_refresh_uses_stable_identity_and_only_shared_folders(monkeypatch, app_config, app_db):
    app_config.PMS_IDENTIFIER = 'server-id'

    class Client(EmbyUsers):
        def _get(self, path):
            return {
                '/Users/Query': {'Items': [{
                    'Id': USER,
                    'Name': 'Viewer',
                    'ConnectLinkType': 'LinkedUser',
                    'ConnectUserName': 'viewer@example.org',
                    'Policy': {'EnableAllFolders': False, 'EnabledFolders': ['FOLDER-GUID']},
                }]},
                '/Library/VirtualFolders/Query': {'Items': [
                    {'ItemId': '42', 'Guid': 'folder-guid'},
                    {'ItemId': '83', 'Guid': 'other-guid'},
                ]},
            }[path]

    monkeypatch.setattr('tautullby.emby_accounts.EmbyAccounts', Client)
    assert webauth.refresh_users()
    details = Users().get_user_details(user_id=emby_user_id(USER))
    assert details['email'] == 'viewer@example.org'
    assert details['shared_libraries'] == ('42',)
    assert details['is_admin'] == 0


def test_unlinked_emby_users_can_keep_a_manual_delivery_address(monkeypatch, app_config, app_db):
    app_config.PMS_IDENTIFIER = 'server-id'
    monkeypatch.setattr(newsletters.newsletter_handler, 'schedule_newsletters', lambda **kwargs: None)

    class Client(EmbyUsers):
        def _get(self, path):
            if path == '/Users/Query':
                return {'Items': [{'Id': USER, 'Name': 'Unlinked viewer'}]}
            assert path == '/Library/VirtualFolders/Query'
            return {'Items': []}

    monkeypatch.setattr('tautullby.emby_accounts.EmbyAccounts', Client)
    assert webauth.refresh_users()
    user_id = emby_user_id(USER)
    assert Users().get_user_details(user_id=user_id)['email'] == ''

    web = webserve.WebInterface()
    assert web.edit_user(user_id=user_id, newsletter_email='manual@example.org') == 'Successfully updated user.'
    newsletter_id = newsletters.add_newsletter_config(newsletters.AGENT_IDS['recently_added'])
    assert newsletters.set_newsletter_config(newsletter_id, newsletter_email_bcc=['manual@example.org'])
    assert web.edit_user(user_id=user_id, newsletter_email='new@example.org') == 'Successfully updated user.'
    assert webauth.refresh_users()
    assert newsletter_delivery.user_recipients()['new@example.org']['user_id'] == user_id
    assert newsletters.get_newsletter_config(newsletter_id)['email_config']['bcc'] == ['new@example.org']
    assert Users().get_user_details(user_id=user_id)['emby_email'] == ''


def test_emby_credentials_use_user_auth_and_do_not_send_app_credentials(app_config):
    app_config.PMS_TOKEN = 'app-key'

    class Client(EmbyUsers):
        def request(self, path, **kwargs):
            assert path == '/Users/AuthenticateByName'
            assert kwargs == {
                'method': 'POST', 'data': {'Username': 'Viewer', 'Pw': 'password'}, 'token': '',
            }
            return SimpleNamespace(ok=True, json=lambda: {
                'User': {'Id': USER, 'Name': 'Viewer', 'Policy': {'IsAdministrator': False}},
                'AccessToken': 'user-token',
            })

    user = Client().authenticate_user(username='Viewer', password='password')
    assert user['user_id'] == str(emby_user_id(USER))
    assert user['server_token'] == 'user-token'
    assert not user['is_admin']


@pytest.mark.parametrize('credentials', [
    {'emby_login': 'connect', 'username': 'viewer@example.org', 'password': 'password'},
    {'emby_login': '1', 'token': 'emby-user-token'},
    {'token': 'emby-server-api-key'},
])
def test_removed_emby_login_methods_are_rejected_before_contacting_the_server(app_config, monkeypatch, credentials):
    app_config.HTTP_EMBY_ADMIN = 1

    def unexpected_server_connection():
        pytest.fail('Unsupported sign-in method contacted the Emby server')

    monkeypatch.setattr(webauth, 'EmbyAccounts', unexpected_server_connection)
    assert webauth.check_credentials(**credentials) == (False, None, None)
