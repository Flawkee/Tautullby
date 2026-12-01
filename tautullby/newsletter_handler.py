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

from io import open
import os
import queue
import shlex
import threading

from apscheduler.triggers.cron import CronTrigger
from email.utils import make_msgid

import tautullby
from tautullby import instances
from tautullby import database
from tautullby import helpers
from tautullby import logger
from tautullby import newsletters, newsletter_delivery, newsletter_reporting


NEWSLETTER_SCHED = None
NEWSLETTER_QUEUE = queue.Queue()


def scheduler():
    return instances.scoped_value('newsletter_scheduler', NEWSLETTER_SCHED, lambda: None)


def reset_scheduler(value):
    global NEWSLETTER_SCHED
    if instances.secondary():
        instances.current().runtime['newsletter_scheduler'] = value
    else:
        NEWSLETTER_SCHED = value


def delivery_queue():
    return instances.scoped_value('newsletter_queue', NEWSLETTER_QUEUE, queue.Queue)


def process_queue(pending=None):
    if pending is None:
        pending = delivery_queue()
    while True:
        params = pending.get()

        if params is None:
            pending.task_done()
            break
        elif params and pending is delivery_queue():
            try:
                notify(**params)
            except Exception as e:
                logger.exception("Tautullby NewsletterHandler :: Newsletter thread exception: %s" % e)

        pending.task_done()

    logger.info("Tautullby NewsletterHandler :: Newsletter thread exiting...")


def start_thread():
    # Newsletters build on their own worker so a long newsletter render
    # cannot stall playback notifications behind it
    logger.info("Tautullby NewsletterHandler :: Starting background newsletter handler thread.")
    thread = threading.Thread(target=instances.bind(process_queue), args=(delivery_queue(),))
    thread.daemon = True
    thread.start()


def stop_thread():
    global NEWSLETTER_QUEUE
    previous = delivery_queue()
    if instances.secondary():
        instances.current().runtime['newsletter_queue'] = queue.Queue()
    else:
        NEWSLETTER_QUEUE = queue.Queue()
    previous.put(None)


def add_newsletter_each(newsletter_id=None, notify_action=None, **kwargs):
    if instances.current() and not instances.current().enabled:
        return
    if not notify_action:
        logger.warn("Tautullby NewsletterHandler :: Notify called but no action received.")
        return

    data = {'newsletter': True,
            'newsletter_id': newsletter_id,
            'notify_action': notify_action}
    data.update(kwargs)
    delivery_queue().put(data)


def schedule_newsletters(newsletter_id=None):
    newsletters_list = newsletters.get_newsletters(newsletter_id=newsletter_id)

    for newsletter in newsletters_list:
        newsletter_job_name = '{} (newsletter_id {})'.format(newsletter['agent_label'], newsletter['id'])

        if newsletter['active']:
            schedule_options = {}
            if newsletter.get('agent_id') in newsletters.CALENDAR_AGENT_IDS:
                details = newsletters.get_newsletter_config(newsletter['id'], load_config_options=False)
                agent = newsletters.get_agent_class(newsletter['agent_id'], config=details['config'])
                if not agent.valid_schedule():
                    logger.error("Invalid calendar schedule for newsletter %s.", newsletter['id'])
                    schedule_newsletter_job(f"newsletter-{newsletter['id']}", remove_job=True)
                    continue
                newsletter['cron'] = newsletter_reporting.calendar_cron(agent.config)
                schedule_options['timezone'] = newsletter_reporting.timezone_for(agent.config['send_timezone'])
            schedule_newsletter_job('newsletter-{}'.format(newsletter['id']), name=newsletter_job_name,
                                    func=add_newsletter_each, args=[newsletter['id'], 'on_cron'],
                                    cron=newsletter['cron'], **schedule_options)
        else:
            schedule_newsletter_job('newsletter-{}'.format(newsletter['id']), name=newsletter_job_name,
                                    remove_job=True)


def schedule_newsletter_job(newsletter_job_id, name='', func=None, remove_job=False,
                            args=None, cron=None, timezone=None):
    if cron:
        values = shlex.split(cron)
        # apscheduler day_of_week uses 0-6 = mon-sun
        values[4] = str((int(values[4]) - 1) % 7) if values[4].isdigit() else values[4]

    if scheduler().get_job(newsletter_job_id):
        if remove_job:
            scheduler().remove_job(newsletter_job_id)
            logger.info("Tautullby NewsletterHandler :: Removed scheduled newsletter: %s" % name)
        else:
            try:
                scheduler().reschedule_job(
                    newsletter_job_id, args=args, trigger=CronTrigger(
                        minute=values[0], hour=values[1], day=values[2], month=values[3], day_of_week=values[4],
                        timezone=timezone or tautullby.SYS_TIMEZONE
                    )
                )
                logger.info("Tautullby NewsletterHandler :: Re-scheduled newsletter: %s" % name)
            except ValueError as e:
                logger.error("Tautullby NewsletterHandler :: Failed to re-schedule newsletter: %s" % e)
    elif not remove_job:
        try:
            scheduler().add_job(
                instances.bind(func), args=args, id=newsletter_job_id, trigger=CronTrigger(
                    minute=values[0], hour=values[1], day=values[2], month=values[3], day_of_week=values[4],
                    timezone=timezone or tautullby.SYS_TIMEZONE
                ),
                misfire_grace_time=None
            )
            logger.info("Tautullby NewsletterHandler :: Scheduled newsletter: %s" % name)
        except ValueError as e:
            logger.error("Tautullby NewsletterHandler :: Failed to schedule newsletter: %s" % e)


def notify(newsletter_id=None, notify_action=None, **kwargs):
    if instances.current() and not instances.current().enabled:
        return False
    logger.info("Tautullby NewsletterHandler :: Preparing newsletter for newsletter_id %s." % newsletter_id)

    newsletter_config = newsletters.get_newsletter_config(newsletter_id=newsletter_id)

    if not newsletter_config:
        logger.error("Tautullby NewsletterHandler :: Unable to prepare newsletter: no config found for newsletter_id %s." % newsletter_id)
        return

    if notify_action == 'on_cron' and not newsletter_config.get('active', True):
        return False

    if notify_action in ('test', 'api'):
        subject = kwargs.pop('subject', None) or newsletter_config['subject']
        body = kwargs.pop('body', None) or newsletter_config['body']
        message = kwargs.pop('message', None) or newsletter_config['message']
    else:
        subject = newsletter_config['subject']
        body = newsletter_config['body']
        message = newsletter_config['message']

    email_msg_id = make_msgid()
    email_reply_msg_id = get_last_newsletter_email_msg_id(newsletter_id=newsletter_id, notify_action=notify_action)

    newsletter_agent = newsletters.get_agent_class(agent_id=newsletter_config['agent_id'],
                                                   config=newsletter_config['config'],
                                                   email_config=newsletter_config['email_config'],
                                                   newsletter_id=newsletter_id,
                                                   newsletter_id_name=newsletter_config['id_name'],
                                                   subject=subject,
                                                   body=body,
                                                   message=message,
                                                   email_msg_id=email_msg_id,
                                                   email_reply_msg_id=email_reply_msg_id)
    if isinstance(newsletter_agent, newsletters.CalendarNewsletter):
        return send_calendar_newsletter(newsletter_agent, newsletter_config, notify_action)

    newsletter_agent.retrieve_data_and_build_text()

    # Set the newsletter state in the db
    newsletter_log_id = set_notify_state(newsletter=newsletter_config,
                                         notify_action=notify_action,
                                         subject=newsletter_agent.subject_formatted,
                                         body=newsletter_agent.body_formatted,
                                         message=newsletter_agent.message_formatted,
                                         filename=newsletter_agent.filename_formatted,
                                         start_date=newsletter_agent.start_date.format('YYYY-MM-DD'),
                                         end_date=newsletter_agent.end_date.format('YYYY-MM-DD'),
                                         start_time=newsletter_agent.start_time,
                                         end_time=newsletter_agent.end_time,
                                         newsletter_uuid=newsletter_agent.uuid,
                                         email_msg_id=email_msg_id)

    # Send the notification
    success = newsletter_agent.send()

    if success:
        set_notify_success(newsletter_log_id)
        logger.info("Tautullby NewsletterHandler :: Newsletter sent for newsletter_id %s." % newsletter_id)
        return True


def send_calendar_newsletter(agent, config, notify_action):
    settings = newsletter_delivery.email_settings(agent.email_config)
    if not settings or not settings.get('smtp_server'):
        logger.error("Set up SMTP delivery for newsletter %s.", agent.newsletter_id)
        return False

    personal = config['agent_id'] in newsletters.PERSONAL_AGENT_IDS
    viewers = newsletter_delivery.user_recipients() if personal else {}
    addresses = newsletter_delivery.configured_addresses(
        newsletter_delivery.recipient_lists(agent.email_config, personal, viewers))
    recipients = {mail: viewers.get(mail) for mail in addresses if not personal or mail in viewers}
    test = notify_action == 'test'
    if test:
        destination = newsletter_delivery.address(agent.config.get('test_recipient'))
        destination = destination or next(iter(addresses), None)
        if not destination or (personal and destination not in viewers):
            logger.error("Set an eligible test recipient for newsletter %s.", agent.newsletter_id)
            return False
        recipients = {destination: viewers.get(destination)}
    if not recipients:
        logger.info("Newsletter %s has no eligible recipients.", agent.newsletter_id)
        return False

    agent.prepare_source()
    sent = False
    attempted = False
    has_report = False
    for email, recipient in recipients.items():
        subscriber = newsletter_delivery.subscriber_for(email)
        if not test and not newsletter_delivery.subscribed(subscriber, agent.newsletter_id):
            continue
        agent.recipient = recipient
        agent.retrieve_data_and_build_text()
        if not agent._has_data():
            continue
        has_report = True
        html = agent._generate_newsletter()
        if agent.template_error:
            continue
        message_id = make_msgid()
        if not test and not newsletter_delivery.claim(agent.newsletter_id, email, agent.start_time, message_id):
            continue
        attempted = True
        success = False
        try:
            reply_id = (newsletter_delivery.previous_message_id(agent.newsletter_id, email)
                        if agent.config['threaded'] and not test else None)
            success = bool(newsletter_delivery.send_recipient(
                settings, subscriber, agent.newsletter_id, agent.subject_formatted,
                html, agent.body_formatted, message_id, reply_id, test=test,
            ))
        except Exception:
            logger.exception("Unable to deliver newsletter %s.", agent.newsletter_id)
        if not test:
            newsletter_delivery.finish(
                agent.newsletter_id, email, agent.start_time, success,
                user_id=recipient['user_id'] if personal else None,
                episode_ids=[item['id'] for item in agent.data.get('new_episodes', [])],
            )
        sent |= success

    if attempted:
        log_id = set_notify_state(
            newsletter=config, notify_action=notify_action, subject=agent.NAME,
            body='', message='', filename='', start_date=agent.start_date.format('YYYY-MM-DD'),
            end_date=agent.end_date.format('YYYY-MM-DD'), start_time=agent.start_time,
            end_time=agent.end_time, newsletter_uuid=agent.uuid, email_msg_id=None,
        )
        if sent:
            set_notify_success(log_id)
    elif not has_report:
        logger.info("Newsletter %s has no eligible data for %s to %s.",
                    agent.newsletter_id, agent.start_date.format('YYYY-MM-DD'),
                    agent.end_date.format('YYYY-MM-DD'))
    return sent


def set_notify_state(newsletter, notify_action, subject, body, message, filename,
                     start_date, end_date, start_time, end_time, newsletter_uuid, email_msg_id):

    if newsletter and notify_action:
        db = database.MonitorDatabase()

        values = {'timestamp': helpers.timestamp(),
                  'uuid': newsletter_uuid,
                  'newsletter_id': newsletter['id'],
                  'agent_id': newsletter['agent_id'],
                  'agent_name': newsletter['agent_name'],
                  'notify_action': notify_action,
                  'subject_text': subject,
                  'body_text': body,
                  'message_text': message,
                  'start_date': start_date,
                  'end_date': end_date,
                  'start_time': start_time,
                  'end_time': end_time,
                  'email_msg_id': email_msg_id,
                  'filename': filename}

        return db.insert(table_name='newsletter_log', value_dict=values)
    else:
        logger.error("Tautullby NewsletterHandler :: Unable to set notify state.")


def set_notify_success(newsletter_log_id):
    db = database.MonitorDatabase()
    db.action("UPDATE newsletter_log SET success = 1 WHERE id = ?", [newsletter_log_id])


def get_last_newsletter_email_msg_id(newsletter_id, notify_action):
    db = database.MonitorDatabase()

    result = db.select_single("SELECT email_msg_id FROM newsletter_log "
                              "WHERE newsletter_id = ? AND notify_action = ? AND success = 1 "
                              "ORDER BY timestamp DESC LIMIT 1", [newsletter_id, notify_action])

    if result:
        return result['email_msg_id']


def get_newsletter(newsletter_uuid=None, newsletter_id_name=None):
    db = database.MonitorDatabase()

    if newsletter_uuid:
        result = db.select_single("SELECT start_date, end_date, uuid, filename FROM newsletter_log "
                                  "WHERE uuid = ?", [newsletter_uuid])
    elif newsletter_id_name:
        result = db.select_single("SELECT start_date, end_date, uuid, filename FROM newsletter_log "
                                  "JOIN newsletters ON newsletters.id = newsletter_log.newsletter_id "
                                  "WHERE id_name = ? AND notify_action != 'test' "
                                  "ORDER BY timestamp DESC LIMIT 1", [newsletter_id_name])
    else:
        result = None

    if result:
        newsletter_uuid = result['uuid']
        start_date = result['start_date']
        end_date = result['end_date']
        newsletter_file = result['filename'] or 'newsletter_%s-%s_%s.html' % (start_date.replace('-', ''),
                                                                              end_date.replace('-', ''),
                                                                              newsletter_uuid)

        newsletter_folder = tautullby.CONFIG.NEWSLETTER_DIR or os.path.join(tautullby.DATA_DIR, 'newsletters')
        newsletter_file_fp = os.path.join(newsletter_folder, newsletter_file)

        if newsletter_file in os.listdir(newsletter_folder):
            try:
                with open(newsletter_file_fp, 'r', encoding='utf-8') as n_file:
                    newsletter = n_file.read()
                return newsletter
            except OSError as e:
                logger.error("Tautullby NewsletterHandler :: Failed to retrieve newsletter '%s': %s" % (newsletter_uuid, e))
        else:
            logger.warn("Tautullby NewsletterHandler :: Newsletter file '%s' is missing." % newsletter_file)
