# -*- coding: utf-8 -*-

#  This file is part of Tautullby.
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

from base64 import b64encode
from collections import defaultdict, OrderedDict
import json
from itertools import groupby
import os
import re
from urllib.parse import quote, urlencode

import arrow
from mako.lookup import TemplateLookup
from mako import exceptions

import tautullby
from tautullby import emby_analytics, instances
from tautullby import common
from tautullby import database
from tautullby import helpers
from tautullby import libraries
from tautullby import logger
from tautullby import newsletter_handler, newsletter_delivery, newsletter_reporting
from tautullby import pmsconnect
from tautullby.notifiers import send_notification, EMAIL


AGENT_IDS = {'recently_added': 0, 'most_watched': 1, 'viewing_recap': 2, 'catch_up': 3}
PERSONAL_AGENT_IDS = (AGENT_IDS['viewing_recap'], AGENT_IDS['catch_up'])
CALENDAR_AGENT_IDS = (AGENT_IDS['most_watched'], *PERSONAL_AGENT_IDS)


def available_newsletter_agents():
    classes = {'recently_added': RecentlyAdded, 'most_watched': MostWatched,
               'viewing_recap': ViewingRecap, 'catch_up': CatchUp}
    return [{'label': cls.NAME, 'name': name, 'id': AGENT_IDS[name], 'class': cls}
            for name, cls in classes.items()]


def available_notification_actions():
    actions = [{'label': 'Schedule',
                'name': 'on_cron',
                'description': 'Trigger a notification on a certain schedule.',
                'subject': 'Tautullby Newsletter',
                'body': 'Tautullby Newsletter',
                'message': '',
                'icon': 'fa-calendar',
                'media_types': ('newsletter',)
                }
               ]

    return actions


def get_agent_class(agent_id=None, config=None, email_config=None, **kwargs):
    if str(agent_id).isdigit():
        agent = get_newsletter_agents(return_dict=True).get(int(agent_id), {}).get('class', Newsletter)
        return agent(config=config, email_config=email_config, **kwargs)
    else:
        return None


def get_newsletter_agents(return_dict=False):
    if return_dict:
        return {a['id']: a for a in available_newsletter_agents()}
    return tuple(a['name'] for a in sorted(available_newsletter_agents(), key=lambda k: k['label']))


def get_newsletters(newsletter_id=None):
    where = where_id = ''
    args = []

    if newsletter_id:
        where = "WHERE "
        if newsletter_id:
            where_id += "newsletters.id = ?"
            args.append(newsletter_id)
        where += " AND ".join([w for w in [where_id] if w])

    db = database.MonitorDatabase()
    result = db.select(
        (
            "SELECT newsletters.id, newsletters.agent_id, newsletters.agent_name, newsletters.agent_label, "
            "newsletters.friendly_name, newsletters.cron, newsletters.active, "
            "MAX(newsletter_log.timestamp) AS last_triggered, newsletter_log.success AS last_success "
            "FROM newsletters "
            "LEFT OUTER JOIN newsletter_log ON newsletters.id = newsletter_log.newsletter_id "
            "%s "
            "GROUP BY newsletters.id"
        ) % where, args=args
    )

    return result


def delete_newsletter(newsletter_id=None):
    db = database.MonitorDatabase()

    if str(newsletter_id).isdigit():
        logger.info("Tautullby Newsletters :: Deleting newsletter_id %s from the database."
                    % newsletter_id)
        db.action("DELETE FROM newsletters WHERE id = ?", args=[newsletter_id])
        if newsletter_handler.scheduler() is not None:
            newsletter_handler.schedule_newsletter_job(f'newsletter-{newsletter_id}', remove_job=True)
        return True
    else:
        return False


def get_newsletter_config(newsletter_id=None, mask_passwords=False, load_config_options=True):
    if str(newsletter_id).isdigit():
        newsletter_id = int(newsletter_id)
    else:
        logger.error("Tautullby Newsletters :: Unable to retrieve newsletter config: invalid newsletter_id %s."
                     % newsletter_id)
        return None

    db = database.MonitorDatabase()
    result = db.select_single("SELECT * FROM newsletters WHERE id = ?", args=[newsletter_id])

    if not result:
        return None

    try:
        config = json.loads(result.pop('newsletter_config', '{}'))
        email_config = json.loads(result.pop('email_config', '{}'))
        newsletter_agent = get_agent_class(agent_id=result['agent_id'],
                                           config=config,
                                           email_config=email_config)
    except Exception as e:
        logger.exception("Tautullby Newsletters :: Failed to get newsletter config options: %s." % e)
        return

    if mask_passwords:
        newsletter_agent.email_config = helpers.mask_config_passwords(newsletter_agent.email_config)

    result['config'] = newsletter_agent.config
    result['email_config'] = newsletter_agent.email_config
    if load_config_options:
        result['config_options'] = newsletter_agent.return_config_options(mask_passwords=mask_passwords)
        result['email_config_options'] = newsletter_agent.return_email_config_options(mask_passwords=mask_passwords)
        fields = newsletter_delivery.recipient_lists(result['email_config'], result['agent_id'] in PERSONAL_AGENT_IDS)
        blocked = newsletter_delivery.blocked_recipients(db, newsletter_id)
        for option in result['email_config_options']:
            field = option['name'].removeprefix('newsletter_email_')
            if field in fields:
                option['value'] = [value for value in fields[field] if newsletter_delivery.address(value) not in blocked]
    else:
        result['config_options'] = []
        result['email_config_options'] = []

    return result


def add_newsletter_config(agent_id=None, **kwargs):
    if str(agent_id).isdigit():
        agent_id = int(agent_id)
    else:
        logger.error("Tautullby Newsletters :: Unable to add new newsletter: invalid agent_id %s."
                     % agent_id)
        return False

    agent = next((a for a in available_newsletter_agents() if a['id'] == agent_id), None)

    if not agent:
        logger.error("Tautullby Newsletters :: Unable to retrieve new newsletter agent: invalid agent_id %s."
                     % agent_id)
        return False

    agent_class = get_agent_class(agent_id=agent['id'])

    keys = {'id': None}
    values = {'agent_id': agent['id'],
              'agent_name': agent['name'],
              'agent_label': agent['label'],
              'id_name': '',
              'friendly_name': '',
              'newsletter_config': json.dumps(agent_class.config),
              'email_config': json.dumps(agent_class.email_config),
              'subject': agent_class.subject,
              'body': agent_class.body,
              'message': agent_class.message
              }

    db = database.MonitorDatabase()
    try:
        db.upsert(table_name='newsletters', key_dict=keys, value_dict=values)
        newsletter_id = db.last_insert_id()
        if agent['id'] in CALENDAR_AGENT_IDS:
            db.action('UPDATE newsletters SET cron = ? WHERE id = ?',
                      [newsletter_reporting.calendar_cron(agent_class.config), newsletter_id])
        logger.info("Tautullby Newsletters :: Added new newsletter agent: %s (newsletter_id %s)."
                    % (agent['label'], newsletter_id))
        blacklist_logger()
        return newsletter_id
    except Exception as e:
        logger.exception("Tautullby Newsletters :: Unable to add newsletter agent: %s." % e)
        return False


def set_newsletter_config(newsletter_id=None, **kwargs):
    db = database.MonitorDatabase()
    try:
        with db.transaction():
            newsletter = _save_newsletter_config(db, newsletter_id, kwargs)
        if not newsletter:
            return False
        logger.info("Tautullby Newsletters :: Updated newsletter agent: %s (newsletter_id %s)."
                    % (newsletter['agent_label'], newsletter_id))
        newsletter_handler.schedule_newsletters(newsletter_id=newsletter_id)
        blacklist_logger()
        return True
    except Exception as e:
        logger.exception("Tautullby Newsletters :: Unable to update newsletter agent: %s." % e)
        return False


def _save_newsletter_config(db, newsletter_id, kwargs):
    newsletter = get_newsletter_config(newsletter_id=newsletter_id, load_config_options=False)
    if not newsletter:
        logger.error("Tautullby Newsletters :: Unable to update newsletter agent: invalid newsletter_id %s."
                     % newsletter_id)
        return False

    config_prefix = 'newsletter_config_'
    email_config_prefix = 'newsletter_email_'

    newsletter_config = {k[len(config_prefix):]: kwargs.pop(k)
                         for k in list(kwargs.keys()) if k.startswith(config_prefix)}
    email_config = {k[len(email_config_prefix):]: kwargs.pop(k)
                    for k in list(kwargs.keys()) if k.startswith(email_config_prefix)}
    recipient_edit = kwargs.pop('newsletter_edit_recipients', None)
    recipient_baseline = kwargs.pop('newsletter_recipient_baseline', None)
    personal = newsletter['agent_id'] in PERSONAL_AGENT_IDS
    previous_fields = newsletter_delivery.recipient_lists(newsletter['email_config'], personal)
    previous_addresses = set(newsletter_delivery.configured_addresses(previous_fields))
    previous_addresses -= newsletter_delivery.blocked_recipients(db, newsletter_id)
    recipient_change = recipient_edit == '1' or (
        recipient_edit is None and any(field in email_config for field in newsletter_delivery.RECIPIENT_FIELDS))
    baseline = json.loads(recipient_baseline) if recipient_edit == '1' and recipient_baseline else None
    added = set()
    for field in newsletter_delivery.RECIPIENT_FIELDS:
        if not recipient_change:
            email_config.pop(field, None)
        elif field in email_config or recipient_edit == '1':
            value = email_config.get(field, [])
            requested = value if isinstance(value, list) else [value] if value else []
            if baseline is None:
                previous_fields[field] = requested
            else:
                original = set(baseline.get(field, []))
                removed = original - set(requested)
                additions = [value for value in requested if value not in original]
                added.update(newsletter_delivery.configured_addresses({field: additions}))
                previous_fields[field] = list(dict.fromkeys(
                    [value for value in previous_fields[field] if value not in removed] + additions))
    if recipient_change:
        email_config.update(previous_fields, recipients_configured=1)

    for cfg in newsletter['config']:
        if cfg in newsletter_config:
            newsletter['config'][cfg] = newsletter_config[cfg]

    for cfg in newsletter['email_config']:
        if cfg in email_config:
            # Check for a password config keys and a blank password from the HTML form
            # so we don't overwrite the existing password with a blank value
            if 'password' in cfg and email_config[cfg] == '    ':
                continue
            newsletter['email_config'][cfg] = email_config[cfg]


    if 'id_name' in kwargs:
        newsletter['id_name'] = kwargs['id_name']
    if 'friendly_name' in kwargs:
        newsletter['friendly_name'] = kwargs['friendly_name']
    if 'subject' in kwargs:
        newsletter['subject'] = kwargs['subject']
    if 'body' in kwargs:
        newsletter['body'] = kwargs['body']
    if 'message' in kwargs:
        newsletter['message'] = kwargs['message']
    if cron := kwargs.get('cron'):
        newsletter['cron'] = cron
    if 'active' in kwargs:
        newsletter['active'] = int(helpers.bool_true(kwargs['active']))

    if newsletter['agent_id'] in CALENDAR_AGENT_IDS:
        agent = get_agent_class(newsletter['agent_id'], config=newsletter['config'])
        if not agent.valid_schedule():
            return False
        newsletter['cron'] = newsletter_reporting.calendar_cron(agent.config)
        newsletter['config'].update(formatted=1, save_only=0, custom_cron=0)

    keys = {'id': newsletter_id}
    values = {
        'id_name': newsletter['id_name'],
        'friendly_name': newsletter['friendly_name'],
        'newsletter_config': json.dumps(newsletter['config']),
        'email_config': json.dumps(newsletter['email_config']),
        'subject': newsletter['subject'],
        'body': newsletter['body'],
        'message': newsletter['message'],
        'cron': newsletter['cron'],
        'active': newsletter['active']
    }

    db.upsert(table_name='newsletters', key_dict=keys, value_dict=values)
    if recipient_change:
        if baseline is None:
            added = set(newsletter_delivery.configured_addresses(newsletter['email_config'])) - previous_addresses
        for email in added:
            newsletter_delivery.subscriber_for(email)
            db.upsert('newsletter_preferences', {'subscribed': 1},
                      {'email': email, 'newsletter_id': newsletter_id})
    return newsletter


def blacklist_logger():
    db = database.MonitorDatabase()
    notifiers = db.select("SELECT newsletter_config, email_config FROM newsletters")

    for n in notifiers:
        config = json.loads(n['newsletter_config'] or '{}')
        logger.blacklist_config(config)
        email_config = json.loads(n['email_config'] or '{}')
        logger.blacklist_config(email_config)


def serve_template(template_name, **kwargs):
    interface_dir = os.path.join(str(tautullby.PROG_DIR), 'data/interfaces/')
    default_dir = os.path.join(str(interface_dir), tautullby.CONFIG.NEWSLETTER_TEMPLATES)
    custom_dir = None if template_name == 'viewing_report.html' else tautullby.CONFIG.NEWSLETTER_CUSTOM_DIR
    output_dir = tautullby.CONFIG.NEWSLETTER_DIR or os.path.join(tautullby.DATA_DIR, 'newsletters')

    if custom_dir and helpers.is_subdir(custom_dir, output_dir):
        logger.error("Tautullby Newsletters :: The custom newsletter template directory overlaps the newsletter "
                     "directory. Using default templates instead.")
        custom_dir = None

    if custom_dir:
        if helpers.allow_mount(custom_dir):
            logger.info("Tautullby Newsletters :: Using custom newsletter template directory.")
            template_dir = custom_dir
        else:
            logger.warn("Tautullby Newsletters :: Custom newsletter template directory is on a mounted path "
                        "which is not allowed. Using default templates instead.")
            template_dir = default_dir
    else:
        template_dir = default_dir

        if not tautullby.CONFIG.NEWSLETTER_INLINE_STYLES and template_name != 'viewing_report.html':
            template_name = template_name.replace('.html', '.internal.html')

    _hplookup = TemplateLookup(directories=[template_dir], default_filters=['unicode', 'h'])

    try:
        template = _hplookup.get_template(template_name)
        return template.render(**kwargs), False
    except:
        logger.exception("Tautullby Newsletters :: Failed to render newsletter template '%s'." % template_name)
        return exceptions.html_error_template().render(), True


def generate_newsletter_uuid():
    uuid = ''
    uuid_exists = 0
    db = database.MonitorDatabase()

    while not uuid or uuid_exists:
        uuid = tautullby.generate_uuid()[:8]
        result = db.select_single(
            "SELECT EXISTS(SELECT uuid FROM newsletter_log WHERE uuid = ?) as uuid_exists", [uuid])
        uuid_exists = result['uuid_exists']

    return uuid


class Newsletter(object):
    NAME = ''
    _DEFAULT_CONFIG = {'custom_cron': 0,
                       'time_frame': 7,
                       'time_frame_units': 'days',
                       'formatted': 1,
                       'threaded': 0,
                       'notifier_id': 0,
                       'filename': '',
                       'save_only': 0}
    _DEFAULT_EMAIL_CONFIG = EMAIL().return_default_config()
    _DEFAULT_EMAIL_CONFIG['from_name'] = 'Tautullby Newsletter'
    _DEFAULT_EMAIL_CONFIG['notifier_id'] = 0
    _DEFAULT_EMAIL_CONFIG['recipients_configured'] = 0
    _DEFAULT_SUBJECT = 'Tautullby Newsletter'
    _DEFAULT_BODY = 'View the newsletter here: {newsletter_url}'
    _DEFAULT_MESSAGE = ''
    _DEFAULT_FILENAME = 'newsletter_{newsletter_uuid}.html'
    _TEMPLATE = ''

    def __init__(self, newsletter_id=None, newsletter_id_name=None, config=None, email_config=None,
                 start_date=None, end_date=None, subject=None, body=None, message=None,
                 email_msg_id=None, email_reply_msg_id=None):
        self.config = self.set_config(config=config, default=self._DEFAULT_CONFIG)
        self.email_config = self.set_config(config=email_config, default=self._DEFAULT_EMAIL_CONFIG)
        self.uuid = generate_newsletter_uuid()

        self.email_msg_id = email_msg_id
        self.email_reply_msg_id = email_reply_msg_id

        self.newsletter_id = newsletter_id
        self.newsletter_id_name = newsletter_id_name or ''
        self.start_date = None
        self.end_date = None

        if end_date:
            try:
                self.end_date = arrow.get(end_date, 'YYYY-MM-DD', tzinfo='local').ceil('day')
            except ValueError:
                pass

        if self.end_date is None:
            self.end_date = arrow.now()

        if start_date:
            try:
                self.start_date = arrow.get(start_date, 'YYYY-MM-DD', tzinfo='local').floor('day')
            except ValueError:
                pass

        if self.start_date is None:
            if self.config['time_frame_units'] == 'years':
                self.start_date = self.end_date.shift(years=-self.config['time_frame'])
            elif self.config['time_frame_units'] == 'months':
                self.start_date = self.end_date.shift(months=-self.config['time_frame'])
            elif self.config['time_frame_units'] == 'weeks':
                self.start_date = self.end_date.shift(weeks=-self.config['time_frame'])
            elif self.config['time_frame_units'] == 'days':
                self.start_date = self.end_date.shift(days=-self.config['time_frame'])
            else:
                self.start_date = self.end_date.shift(hours=-self.config['time_frame'])

        self.end_time = self.end_date.timestamp()
        self.start_time = self.start_date.timestamp()

        self.parameters = {}
        self.subject = subject or self._DEFAULT_SUBJECT
        self.body = body or self._DEFAULT_BODY
        self.message = message or self._DEFAULT_MESSAGE
        self.filename = self.config['filename'] or self._DEFAULT_FILENAME

        if not self.filename.endswith('.html'):
            self.filename += '.html'

        self.subject_formatted = ''
        self.body_formatted = ''
        self.message_formatted = ''
        self.filename_formatted = ''
        self.filepath = ''

        self.data = {}
        self.newsletter = None
        self._inline_posters = {}
        self._inline_poster_bytes = 0

        self.is_preview = False
        self.template_error = None

    def set_config(self, config=None, default=None):
        return self._validate_config(config=config, default=default)

    def _validate_config(self, config=None, default=None):
        if config is None:
            return default.copy()

        new_config = {}
        for k, v in default.items():
            if isinstance(v, int):
                new_config[k] = helpers.cast_to_int(config.get(k, v))
            elif isinstance(v, list):
                c = config.get(k, v)
                if not isinstance(c, list):
                    new_config[k] = [c]
                else:
                    new_config[k] = c
            else:
                new_config[k] = config.get(k, v)

        return new_config

    def retrieve_data_and_build_text(self):
        self._inline_posters.clear()
        self._inline_poster_bytes = 0
        self.retrieve_data()
        self.parameters = self.build_params()
        self.subject_formatted, self.body_formatted, self.message_formatted = self.build_text()
        self.filename_formatted = self.build_filename()
        self.filepath = self.validate_filepath()

    def _image_fields(self, img, rating_key, title, *, embed=True, **options):
        from tautullby.notification_handler import get_img_info, set_hash_image_info

        if not img:
            if not embed or not rating_key:
                return '', ''
            img = '/Items/{}/Images/Primary'.format(quote(str(rating_key), safe=''))
        request = dict(options, img=img, rating_key=rating_key)
        if newsletter_delivery.image_base(self.is_preview):
            return set_hash_image_info(**request), ''

        service = helpers.get_img_service(include_inline=True)
        if service in ('imgur', 'cloudinary'):
            url = get_img_info(title=title, **request).get('img_url')
            if url:
                return '', url
        if service != 'inline' or not embed:
            return '', ''

        # Keep the HTML portable and leave room for the MIME encoding and message text.
        key = tuple(request.items())
        if key not in self._inline_posters:
            self._inline_posters[key] = ''
            remaining = 6 * 1024 * 1024 - self._inline_poster_bytes
            if remaining > 0:
                result = pmsconnect.PmsConnect().get_image(img_format='jpg', **request)
                if result:
                    content, content_type = result
                    mime = content_type.partition(';')[0].lower()
                    if content and len(content) <= remaining and mime in ('image/jpeg', 'image/png', 'image/gif'):
                        self._inline_posters[key] = f'data:{mime};base64,{b64encode(content).decode("ascii")}'
                        self._inline_poster_bytes += len(content)
        return '', self._inline_posters[key]

    def retrieve_data(self):
        pass

    def _has_data(self):
        return False

    def raw_data(self, preview=False):
        if preview:
            self.is_preview = True

        self.retrieve_data_and_build_text()

        # Convert CustomArrow to string
        from tautullby.notification_handler import CustomArrow
        parameters = {k: str(v) if isinstance(v, CustomArrow) else v for k, v in self.parameters.items()}

        return {'title': self.NAME,
                'parameters': parameters,
                'data': self.data}

    def generate_newsletter(self, preview=False):
        if preview:
            self.is_preview = True

        self.retrieve_data_and_build_text()

        return self._generate_newsletter()

    def _generate_newsletter(self):
        logger.info("Tautullby Newsletters :: Generating newsletter%s." % (' preview' if self.is_preview else ''))

        newsletter_rendered, self.template_error = serve_template(
            template_name=self._TEMPLATE,
            uuid=self.uuid,
            subject=self.subject_formatted,
            body=self.body_formatted,
            message=self.message_formatted,
            parameters=self.parameters,
            data=self.data,
            preview=self.is_preview
        )

        if self.template_error:
            return newsletter_rendered

        # Force Tautullby footer
        if '<!-- FOOTER MESSAGE - DO NOT REMOVE -->' in newsletter_rendered:
            newsletter_rendered = newsletter_rendered.replace(
                '<!-- FOOTER MESSAGE - DO NOT REMOVE -->',
                'Newsletter generated by <a href="https://github.com/Flawkee/Tautullby" target="_blank" '
                'style="text-decoration: underline;color: inherit;font-size: inherit;">Tautullby</a>.'
            )

        else:
            msg = ('<div style="text-align: center;padding-top: 100px;padding-bottom: 100px;">'
                   '<p style="font-family: \'Open Sans\', Helvetica, Arial, sans-serif;color: #282A2D;'
                   'font-size: 18px;line-height: 30px;">'
                   'The Tautullby newsletter footer was removed from the newsletter template.<br>'
                   'Please leave the footer in place as it is unobtrusive and supports '
                   '<a href="https://github.com/Flawkee/Tautullby" target="_blank">Tautullby</a>.<br>Thank you.'
                   '</p></div>')
            newsletter_rendered = re.sub(r'(<body.*?>)', r'\1' + msg, newsletter_rendered)

        return newsletter_rendered

    def send(self):
        self.newsletter = self._generate_newsletter()

        if self.template_error:
            logger.error("Tautullby Newsletters :: %s newsletter failed to render template. Newsletter not sent." % self.NAME)
            return False

        if not self._has_data():
            logger.info("Tautullby Newsletters :: %s newsletter has no data. Newsletter not sent." % self.NAME)
            return False

        self._save()

        if self.config['save_only']:
            return True

        return self._send()

    def _save(self):
        try:
            with open(self.filepath, 'wb') as n_file:
                for line in self.newsletter.splitlines():
                    if '<!-- IGNORE SAVE -->' not in line:
                        n_file.write((line + '\r\n').encode('utf-8'))
                        #n_file.write(line.strip())

            logger.info("Tautullby Newsletters :: %s newsletter saved to '%s'" % (self.NAME, self.filename_formatted))
        except OSError as e:
            logger.error("Tautullby Newsletters :: Failed to save %s newsletter to '%s': %s"
                         % (self.NAME, self.filename_formatted, e))

    def _send(self):
        if self.config['formatted']:
            newsletter_stripped = ''.join(l.strip() for l in self.newsletter.splitlines())

            plaintext = 'HTML email support is required to view the newsletter.\n'
            if tautullby.CONFIG.NEWSLETTER_SELF_HOSTED and helpers.public_base_url():
                plaintext += self._DEFAULT_BODY.format(**self.parameters)

            email_reply_msg_id = self.email_reply_msg_id if self.config['threaded'] else None

            if self.newsletter_id:
                settings = newsletter_delivery.email_settings(self.email_config)
                addresses = newsletter_delivery.configured_addresses(settings)
                if settings is not None:
                    sent = False
                    for email in addresses:
                        subscriber = newsletter_delivery.subscriber_for(email)
                        sent |= bool(newsletter_delivery.send_recipient(
                            settings, subscriber, self.newsletter_id, self.subject_formatted,
                            newsletter_stripped, plaintext, self.email_msg_id, email_reply_msg_id,
                        ))
                    return sent

            if self.email_config['notifier_id']:
                return send_notification(
                    notifier_id=self.email_config['notifier_id'],
                    subject=self.subject_formatted,
                    body=newsletter_stripped,
                    plaintext=plaintext,
                    msg_id=self.email_msg_id,
                    reply_msg_id=email_reply_msg_id,
                    inline_images=True
                )

            else:
                email = EMAIL(config=self.email_config)
                return email.notify(
                    subject=self.subject_formatted,
                    body=newsletter_stripped,
                    plaintext=plaintext,
                    msg_id=self.email_msg_id,
                    reply_msg_id=email_reply_msg_id,
                    inline_images=True
                )
        elif self.config['notifier_id']:
            return send_notification(
                    notifier_id=self.config['notifier_id'],
                    subject=self.subject_formatted,
                    body=self.body_formatted
                )

    def build_params(self):
        parameters = self._build_params()

        return parameters

    def _build_params(self):
        from tautullby.notification_handler import CustomArrow
        
        date_format = helpers.momentjs_to_arrow(tautullby.CONFIG.DATE_FORMAT)

        public_url = helpers.public_base_url() if tautullby.CONFIG.NEWSLETTER_SELF_HOSTED else ''
        base_url = (public_url or helpers.get_tautullby_url().rstrip('/') + '/') + 'newsletter/'

        parameters = {
            'server_name': helpers.pms_name(),
            'start_date': CustomArrow(self.start_date, date_format),
            'end_date': CustomArrow(self.end_date, date_format),
            'current_year': self.start_date.year,
            'current_month': self.start_date.month,
            'current_day': self.start_date.day,
            'current_hour': self.start_date.hour,
            'current_minute': self.start_date.minute,
            'current_second': self.start_date.second,
            'current_weekday': self.start_date.isocalendar()[2],
            'current_week': self.start_date.isocalendar()[1],
            'week_number': self.start_date.isocalendar()[1],
            'newsletter_time_frame': self.config['time_frame'],
            'newsletter_time_frame_units': self.config['time_frame_units'],
            'newsletter_url': instances.scoped_url(base_url + self.uuid),
            'newsletter_static_url': instances.scoped_url(base_url + 'id/' + self.newsletter_id_name),
            'newsletter_uuid': self.uuid,
            'newsletter_id': self.newsletter_id,
            'newsletter_id_name': self.newsletter_id_name,
            'newsletter_password': tautullby.CONFIG.NEWSLETTER_PASSWORD
        }

        return parameters

    def build_text(self):
        from tautullby.notification_handler import CustomFormatter
        custom_formatter = CustomFormatter()

        try:
            subject = custom_formatter.format(str(self.subject), **self.parameters)
        except LookupError as e:
            logger.warn("Tautullby Newsletter :: Unable to parse parameter %s in newsletter subject. Using fallback." % e)
            subject = str(self._DEFAULT_SUBJECT).format(**self.parameters)
        except Exception as e:
            logger.warn("Tautullby Newsletter :: Unable to parse custom newsletter subject: %s. Using fallback." % e, exc_info=True)
            subject = str(self._DEFAULT_SUBJECT).format(**self.parameters)

        try:
            body = custom_formatter.format(str(self.body), **self.parameters)
        except LookupError as e:
            logger.warn("Tautullby Newsletter :: Unable to parse parameter %s in newsletter body. Using fallback." % e)
            body = str(self._DEFAULT_BODY).format(**self.parameters)
        except Exception as e:
            logger.warn("Tautullby Newsletter :: Unable to parse custom newsletter body: %s. Using fallback." % e, exc_info=True)
            body = str(self._DEFAULT_BODY).format(**self.parameters)

        try:
            message = custom_formatter.format(str(self.message), **self.parameters)
        except LookupError as e:
            logger.warn("Tautullby Newsletter :: Unable to parse parameter %s in newsletter message. Using fallback." % e)
            message = str(self._DEFAULT_MESSAGE).format(**self.parameters)
        except Exception as e:
            logger.warn("Tautullby Newsletter :: Unable to parse custom newsletter message: %s. Using fallback." % e, exc_info=True)
            message = str(self._DEFAULT_MESSAGE).format(**self.parameters)

        return subject, body, message

    def build_filename(self, filename=None):
        from tautullby.notification_handler import CustomFormatter
        custom_formatter = CustomFormatter()

        if filename is None:
            filename = self.filename

        try:
            filename = custom_formatter.format(str(filename), **self.parameters)
        except LookupError as e:
            logger.warn("Tautullby Newsletter :: Unable to parse parameter %s in newsletter filename. Using fallback." % e)
            filename = str(self._DEFAULT_FILENAME).format(**self.parameters)
        except Exception as e:
            logger.warn("Tautullby Newsletter :: Unable to parse custom newsletter filename: %s. Using fallback." % e, exc_info=True)
            filename = str(self._DEFAULT_FILENAME).format(**self.parameters)

        return filename

    def validate_filepath(self):
        newsletter_folder = tautullby.CONFIG.NEWSLETTER_DIR or os.path.join(tautullby.DATA_DIR, 'newsletters')
        filepath = os.path.join(newsletter_folder, self.filename_formatted)

        if not helpers.is_subdir(filepath, newsletter_folder):
            # Force newsletter file path into the newsletter folder
            logger.warn("Tautullby Newsletters :: Newsletter file path is outside of the newsletter folder. "
                        "Using default filename.")
            self.filename_formatted = self.build_filename(self._DEFAULT_FILENAME)
            filepath = os.path.join(newsletter_folder, self.filename_formatted)

        # In case the user has deleted it manually
        if not os.path.exists(newsletter_folder):
            os.makedirs(newsletter_folder)

        return filepath

    def return_config_options(self, mask_passwords=False):
        config_options = self._return_config_options()

        # Mask password config options
        if mask_passwords:
            helpers.mask_config_passwords(config_options)

        return config_options

    def _return_config_options(self):
        config_options = []
        return config_options

    def return_email_config_options(self, mask_passwords=False):
        config_options = EMAIL(self.email_config).return_config_options(mask_passwords=mask_passwords)
        for c in config_options:
            c['name'] = 'newsletter_' + c['name']
        return config_options


class RecentlyAdded(Newsletter):
    """
    Recently Added Newsletter
    """
    NAME = 'Recently Added'
    _DEFAULT_CONFIG = Newsletter._DEFAULT_CONFIG.copy()
    _DEFAULT_CONFIG['incl_libraries'] = []
    _DEFAULT_SUBJECT = 'Recently Added to {server_name}! ({end_date})'
    _DEFAULT_BODY = 'View the newsletter here: {newsletter_url}'
    _DEFAULT_MESSAGE = ''
    _TEMPLATE = 'recently_added.html'

    def _get_recently_added(self, media_type=None):
        from tautullby.notification_handler import format_group_index

        pms_connect = pmsconnect.PmsConnect()

        recently_added = []
        done = False
        start = 0

        while not done:
            recent_items = pms_connect.get_recently_added_details(start=str(start), count='10', media_type=media_type)
            filtered_items = [i for i in recent_items['recently_added']
                              if self.start_time < helpers.cast_to_int(i['added_at'])]
            if len(filtered_items) < 10:
                done = True
            else:
                start += 10

            recently_added.extend(filtered_items)

        if media_type in ('movie', 'other_video'):
            movie_list = []
            for item in recently_added:
                # Filter included libraries
                if item['section_id'] not in self.config['incl_libraries']:
                    continue

                if self.start_time < helpers.cast_to_int(item['added_at']) < self.end_time:
                    movie_list.append(item)

            recently_added = movie_list

        if media_type == 'show':
            shows_list = []
            show_rating_keys = []
            for item in recently_added:
                # Filter included libraries
                if item['section_id'] not in self.config['incl_libraries']:
                    continue

                if item['media_type'] == 'show':
                    show_rating_key = item['rating_key']
                elif item['media_type'] == 'season':
                    show_rating_key = item['parent_rating_key']
                elif item['media_type'] == 'episode':
                    show_rating_key = item['grandparent_rating_key']

                if show_rating_key in show_rating_keys:
                    continue

                show_metadata = pms_connect.get_metadata_details(show_rating_key, media_info=False)
                children = pms_connect.get_item_children(show_rating_key, media_type=media_type, get_grandchildren=True)
                filtered_children = [i for i in children['children_list']
                                     if self.start_time < helpers.cast_to_int(i['added_at']) < self.end_time]
                filtered_children.sort(key=lambda x: helpers.cast_to_int(x['parent_media_index']))

                if not filtered_children:
                    continue

                seasons = []
                for (index, title), children in groupby(filtered_children,
                                                        key=lambda x: (x['parent_media_index'], x['parent_title'])):
                    episodes = list(children)
                    num, num00 = format_group_index([helpers.cast_to_int(d['media_index']) for d in episodes])

                    seasons.append({'media_index': index,
                                    'title': title,
                                    'episode_range': num00,
                                    'episode_count': len(episodes),
                                    'episode': episodes})

                num, num00 = format_group_index([helpers.cast_to_int(d['media_index']) for d in seasons])

                show_metadata['season_range'] = num00
                show_metadata['season_count'] = len(seasons)
                show_metadata['season'] = seasons

                shows_list.append(show_metadata)
                show_rating_keys.append(show_rating_key)

            recently_added = shows_list

        if media_type == 'artist':
            artists_list = []
            artist_rating_keys = []
            for item in recently_added:
                # Filter included libraries
                if item['section_id'] not in self.config['incl_libraries']:
                    continue

                if item['media_type'] == 'artist':
                    artist_rating_key = item['rating_key']
                elif item['media_type'] == 'album':
                    artist_rating_key = item['parent_rating_key']
                elif item['media_type'] == 'track':
                    artist_rating_key = item['grandparent_rating_key']

                if artist_rating_key in artist_rating_keys:
                    continue

                artist_metadata = pms_connect.get_metadata_details(artist_rating_key, media_info=False)
                children = pms_connect.get_item_children(artist_rating_key, media_type=media_type)
                filtered_children = [i for i in children['children_list']
                                     if self.start_time < helpers.cast_to_int(i['added_at']) < self.end_time]
                filtered_children.sort(key=lambda x: x['added_at'])

                if not filtered_children:
                    continue

                albums = []
                for a in filtered_children:
                    album_metadata = pms_connect.get_metadata_details(a['rating_key'], media_info=False)
                    album_metadata['track_count'] = helpers.cast_to_int(album_metadata['children_count'])
                    albums.append(album_metadata)

                artist_metadata['album_count'] = len(albums)
                artist_metadata['album'] = albums

                artists_list.append(artist_metadata)
                artist_rating_keys.append(artist_rating_key)

            recently_added = artists_list

        return recently_added

    def retrieve_data(self):
        if not self.config['incl_libraries']:
            logger.warn("Tautullby Newsletters :: Failed to retrieve %s newsletter data: no libraries selected." % self.NAME)

        media_types = set()
        for s in self._get_sections():
            if str(s['section_id']) in self.config['incl_libraries']:
                if s['section_type'] == 'movie' and s['agent'] in ('com.emby_app.agents.none', 'tv.emby.agents.none', 'emby:homevideos'):
                    media_types.add('other_video')
                elif s['agent'] == 'emby:mixed':
                    media_types.update(('movie', 'show', 'artist', 'other_video'))
                else:
                    media_types.add(s['section_type'])

        recently_added = defaultdict(list)
        for media_type in media_types:
            if media_type not in recently_added:
                recently_added[media_type] = self._get_recently_added(media_type)

        movies = recently_added.get('movie', [])
        shows = recently_added.get('show', [])
        artists = recently_added.get('artist', [])
        albums = [a for artist in artists for a in artist['album']]
        other_video = recently_added.get('other_video', [])

        for item in movies + shows + albums + other_video:
            album = item['media_type'] == 'album'
            item['thumb_hash'], item['thumb_url'] = self._image_fields(
                item['thumb'], item['rating_key'], item['title'],
                width=150, height=150 if album else 225, fallback='cover' if album else 'poster')
            item['art_hash'], item['art_url'] = self._image_fields(
                item['art'], item['rating_key'], item['title'], embed=False,
                width=500, height=280, opacity=25, background='282828', blur=3, fallback='art')
            item['poster_url'] = item['thumb_url']  # Keep for backwards compatibility

        self.data['recently_added'] = recently_added

        return self.data

    def _has_data(self):
        recently_added = self.data.get('recently_added')
        if recently_added and (
                recently_added.get('movie') or
                recently_added.get('show') or
                recently_added.get('artist') or
                recently_added.get('other_video')):
            return True

        return False

    def _get_sections(self):
        return libraries.Libraries().get_sections()

    def _get_sections_options(self):
        sections = {}
        for s in self._get_sections():
            if s['section_type'] != 'photo':
                if s['section_type'] == 'movie' and s['agent'] in ('com.emby_app.agents.none', 'tv.emby.agents.none', 'emby:homevideos'):
                    library_type = 'other_video'
                else:
                    library_type = s['section_type']
                group = sections.get(library_type, [])
                group.append({'value': s['section_id'],
                              'text': s['section_name']})
                sections[library_type] = group

        groups = OrderedDict([(k, v) for k, v in [
            ('Movie Libraries', sections.get('movie')),
            ('TV Show Libraries', sections.get('show')),
            ('Music Libraries', sections.get('artist')),
            ('Other Video Libraries', sections.get('other_video'))
        ] if v is not None])

        return groups

    def build_params(self):
        parameters = self._build_params()

        newsletter_libraries = []
        for s in self._get_sections():
            if str(s['section_id']) in self.config['incl_libraries']:
                newsletter_libraries.append(s['section_name'])

        parameters['newsletter_libraries'] = ', '.join(sorted(newsletter_libraries))
        parameters['pms_identifier'] = tautullby.CONFIG.PMS_IDENTIFIER
        parameters['pms_web_url'] = tautullby.CONFIG.PMS_WEB_URL

        recently_added = self.data['recently_added']
        parameters['movie_count'] = len(recently_added['movie'])
        parameters['show_count'] = len(recently_added['show'])
        parameters['season_count'] = sum(show['season_count'] for show in recently_added['show'])
        parameters['episode_count'] = sum(season['episode_count'] for show in recently_added['show'] for season in show['season'])
        parameters['artist_count'] = len(recently_added['artist'])
        parameters['album_count'] = sum(artist['album_count'] for artist in recently_added['artist'])
        parameters['track_count'] = sum(album['track_count'] for artist in recently_added['artist'] for album in artist['album'])
        parameters['other_video_count'] = len(recently_added['other_video'])

        return parameters

    def _return_config_options(self):
        config_options = [
            {'label': 'Included Libraries',
             'value': self.config['incl_libraries'],
             'description': 'Select the libraries to include in the newsletter.',
             'name': 'newsletter_config_incl_libraries',
             'input_type': 'selectize',
             'select_options': self._get_sections_options(),
             'select_all': True
             }
        ]

        return config_options

class CalendarNewsletter(Newsletter):
    FREQUENCIES = ('weekly', 'monthly')
    _DEFAULT_CONFIG = dict(Newsletter._DEFAULT_CONFIG, frequency='weekly',
                           send_time='09:00', send_timezone='system', week_start=0, test_recipient='')
    _DEFAULT_BODY = 'Your {period_name} newsletter from {server_name}.'
    _TEMPLATE = 'viewing_report.html'

    def __init__(self, **kwargs):
        anchor = kwargs.pop('as_of', None)
        self.recipient = kwargs.pop('recipient', None)
        self.source = None
        super().__init__(**kwargs)
        schedule = self.config if self.valid_schedule() else self._DEFAULT_CONFIG
        start, end = newsletter_reporting.calendar_window(schedule, now=anchor)
        self.start_time, self.end_time = int(start.timestamp()), int(end.timestamp())
        self.start_date, self.end_date = start, end.shift(seconds=-1)

    def valid_schedule(self):
        return newsletter_reporting.valid_schedule(self.config, self.FREQUENCIES)

    def _return_config_options(self):
        fields = [
            ('frequency', 'Frequency', 'Send after each complete calendar period.', 'select',
             {frequency: frequency.capitalize() for frequency in self.FREQUENCIES}),
            ('send_time', 'Send Time', 'Local time in 24-hour format, such as 09:00.', 'text', {}),
            ('send_timezone', 'Send Time Zone', 'Enter an IANA time zone such as Asia/Jerusalem, or leave system for the server time zone.', 'text', {}),
            ('week_start', 'First Day of Week', 'Weekly reports are sent on this day and cover the previous week.', 'select',
             dict(enumerate(['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']))),
            ('test_recipient', 'Test Recipient', 'Send tests to this email address. For a personal newsletter, enter the address of an eligible Emby viewer.', 'text', {}),
        ]
        return [{'name': 'newsletter_config_' + key, 'label': label, 'description': description,
                 'value': self.config[key], 'input_type': field_type, 'select_options': options}
                for key, label, description, field_type, options in fields]

    def build_params(self):
        params = super().build_params()
        params['period_name'] = {'weekly': 'weekly', 'monthly': 'monthly', 'yearly': 'yearly'}.get(
            self.config['frequency'], 'weekly')
        return params

    def _base_report(self):
        return {'name': self.NAME, 'window': self.start_date.format('MMM D, YYYY') + ' – ' +
                self.end_date.format('MMM D, YYYY'), 'recipient': self.recipient and self.recipient['friendly_name']}

    def prepare_source(self):
        self.source = newsletter_reporting.history_in_window(self.start_time, self.end_time)
        self.coverage_start = newsletter_reporting.coverage_start()

    def _coverage(self):
        first = self.coverage_start
        return (arrow.get(first).to(self.start_date.tzinfo).format('MMM D, YYYY')
                if first and self.start_time < first < self.end_time else '')

    def _has_data(self):
        return bool(self.data.get('has_data'))

    def _poster_url(self, rating_key, thumb, title):
        if self.is_preview:
            if not thumb and not rating_key:
                return ''
            return tautullby.HTTP_ROOT + 'pms_image_proxy?' + urlencode({
                'img': thumb or '/Items/{}/Images/Primary'.format(quote(str(rating_key), safe='')),
                'rating_key': rating_key, 'width': 90, 'height': 135, 'fallback': 'poster',
            })

        image_hash, url = self._image_fields(thumb, rating_key, title, width=90, height=135, fallback='poster')
        return newsletter_delivery.image_base() + image_hash if image_hash else url

    def _links(self, stats):
        for section in ('top_movies', 'top_series'):
            for item in stats[section]:
                item['url'] = helpers.media_item_url(item['id'])
                item['poster'] = self._poster_url(item['id'], item['thumb'], item['title'])


class MostWatched(CalendarNewsletter):
    NAME = 'Most Watched'
    _DEFAULT_SUBJECT = 'Most watched on {server_name} ({end_date})'

    def retrieve_data(self):
        if self.source is None:
            self.prepare_source()
        stats = newsletter_reporting.summarize(self.source, self.start_time, self.end_time)
        self._links(stats)
        self.data = dict(self._base_report(), stats=stats, has_data=stats['has_viewing'],
                         coverage=self._coverage())


class ViewingRecap(CalendarNewsletter):
    NAME = 'Your Viewing Recap'
    FREQUENCIES = ('weekly', 'monthly', 'yearly')
    _DEFAULT_SUBJECT = 'Your {period_name} viewing recap ({end_date})'

    def prepare_source(self):
        super().prepare_source()
        self.client = pmsconnect.PmsConnect()
        self.native_users = newsletter_reporting.native_users(self.client) if any(
            row['user_id'] for row in self.source) else {}

    def retrieve_data(self):
        self.data = self._base_report()
        if not self.recipient:
            self.data['empty'] = 'Choose an eligible Emby viewer to preview this newsletter.'
            return
        if self.source is None:
            self.prepare_source()
        user_id = self.recipient['user_id']
        scope = newsletter_reporting.visible_history(
            self.source, self.recipient, self.client, self.native_users.get(user_id))
        personal = [row for row in scope if row['user_id'] == user_id]
        stats = newsletter_reporting.summarize(personal, self.start_time, self.end_time)
        server = newsletter_reporting.summarize(scope, self.start_time, self.end_time)
        self._links(stats)
        self._links(server)
        self.data.update(stats=stats, server=server, has_data=stats['has_viewing'],
                         comparison=newsletter_reporting.comparison(scope, user_id, self.start_time, self.end_time),
                         top_genres=emby_analytics.genres(personal, self.start_time, self.end_time, limit=5),
                         coverage=self._coverage())
        if self.config['frequency'] == 'yearly':
            self.data['busiest'] = newsletter_reporting.busiest_month(
                personal, self.start_time, self.end_time, self.start_date.tzinfo)


class CatchUp(CalendarNewsletter):
    NAME = 'Catch Up on Your Shows'
    FREQUENCIES = ('weekly',)
    _DEFAULT_SUBJECT = 'Catch up on your shows ({end_date})'

    def prepare_source(self):
        self.client = pmsconnect.PmsConnect()
        self.source = newsletter_reporting.new_episodes(self.client, self.start_time, self.end_time)
        self.native_users = newsletter_reporting.native_users(self.client) if self.source else {}

    def retrieve_data(self):
        self.data = self._base_report()
        if not self.recipient:
            self.data['empty'] = 'Choose an eligible Emby viewer to preview this newsletter.'
            return
        if self.source is None:
            self.prepare_source()
        user_id = self.recipient['user_id']
        episodes = newsletter_reporting.catch_up(self.client, user_id, self.native_users.get(user_id), self.source)
        for episode in episodes:
            episode['url'] = helpers.media_item_url(episode['id'])
            episode['poster'] = self._poster_url(episode['series_id'], episode['series_thumb'], episode['series'])
        self.data.update(new_episodes=episodes, has_data=bool(episodes),
                         empty='No new unwatched episodes from your shows this week.')
