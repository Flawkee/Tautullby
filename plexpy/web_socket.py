# -*- coding: utf-8 -*-

# This file is part of Tautulli.
#
#  Tautulli is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Tautulli is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Tautulli.  If not, see <http://www.gnu.org/licenses/>.

# Mostly borrowed from https://github.com/trakt/Plex-Trakt-Scrobbler

import json
import ssl
import threading
from urllib.parse import urlsplit, urlunsplit

import certifi
import websocket

import plexpy
from plexpy import activity_handler
from plexpy import activity_pinger
from plexpy import activity_processor
from plexpy import logger
from plexpy import plextv
from plexpy.emby import EmbyClient


name = 'websocket'
opcode_data = (websocket.ABNF.OPCODE_TEXT, websocket.ABNF.OPCODE_BINARY)
listener_lock = threading.Lock()
listener = None
listener_stop = None
pong_timer = None
pong_count = 0


def start_thread():
    global listener, listener_stop

    if not plexpy.CONFIG.PMS_TOKEN:
        return
    with listener_lock:
        if listener and listener.is_alive() and not listener_stop.is_set():
            return
        listener_stop = threading.Event()
        listener = threading.Thread(target=run, args=(listener_stop,),
                                    name='emby-websocket', daemon=True)
        listener.start()


def on_connect():
    if plexpy.PLEX_SERVER_UP is None:
        plexpy.PLEX_SERVER_UP = True

    if not plexpy.PLEX_SERVER_UP:
        logger.info("Tautullby WebSocket :: Emby Server is back up.")
        plexpy.PLEX_SERVER_UP = True

        if activity_handler.ACTIVITY_SCHED.get_job('on_intdown'):
            logger.debug("Tautullby WebSocket :: Cancelling scheduled Emby server down callback.")
            activity_handler.schedule_callback('on_intdown', remove_job=True)
        else:
            on_intup()

    plexpy.initialize_scheduler()
    if plexpy.CONFIG.WEBSOCKET_MONITOR_PING_PONG:
        send_ping()


def on_disconnect():
    if plexpy.PLEX_SERVER_UP is None:
        plexpy.PLEX_SERVER_UP = False

    if plexpy.PLEX_SERVER_UP:
        logger.info("Tautullby WebSocket :: Unable to get a response from the server, Emby server is down.")
        plexpy.PLEX_SERVER_UP = False

        logger.debug("Tautullby WebSocket :: Scheduling Emby server down callback in %d seconds.",
                     plexpy.CONFIG.NOTIFY_SERVER_CONNECTION_THRESHOLD)
        activity_handler.schedule_callback('on_intdown', func=on_intdown,
                                           seconds=plexpy.CONFIG.NOTIFY_SERVER_CONNECTION_THRESHOLD)

    activity_processor.ActivityProcessor().set_temp_stopped()
    plexpy.initialize_scheduler()


def on_intdown():
    plextv.notify_token_expired()
    plexpy.NOTIFY_QUEUE.put({'notify_action': 'on_intdown'})


def on_intup():
    plexpy.NOTIFY_QUEUE.put({'notify_action': 'on_intup'})


def reconnect():
    shutdown()
    logger.info("Tautullby WebSocket :: Reconnecting websocket...")
    start_thread()


def shutdown():
    with listener_lock:
        if listener_stop:
            listener_stop.set()
    close()


def close():
    logger.info("Tautullby WebSocket :: Disconnecting websocket.")
    with listener_lock:
        connected = plexpy.WEBSOCKET
        plexpy.WEBSOCKET = None
        plexpy.WS_CONNECTED = False
    if connected:
        connected.close()


def send_ping():
    ws = plexpy.WEBSOCKET
    if plexpy.WS_CONNECTED and ws:
        try:
            ws.ping("Hi?")
        except (OSError, websocket.WebSocketException):
            close()
            return

        global pong_timer
        pong_timer = threading.Timer(5.0, wait_pong)
        pong_timer.daemon = True
        pong_timer.start()


def wait_pong():
    global pong_count
    pong_count += 1

    logger.warn("Tautullby WebSocket :: Failed to receive pong from websocket, ping attempt %s." % str(pong_count))

    if pong_count >= plexpy.CONFIG.WEBSOCKET_CONNECTION_ATTEMPTS:
        pong_count = 0
        close()


def receive_pong():
    # logger.debug("Tautullby WebSocket :: Received pong.")
    global pong_timer
    global pong_count
    if pong_timer:
        pong_timer = pong_timer.cancel()
        pong_count = 0


def connection_options(client=None):
    client = client or EmbyClient()
    if not client.api_url:
        return None, None, None
    parts = urlsplit(client.api_url)
    socket_path = parts.path[:-len('/emby')] + '/embywebsocket'
    secure = parts.scheme == 'https'
    uri = urlunsplit(('wss' if secure else 'ws', parts.netloc, socket_path, '', ''))
    if secure:
        if plexpy.CONFIG.VERIFY_SSL_CERT:
            context = ssl.create_default_context()
            context.load_verify_locations(certifi.where())
            sslopt = {'context': context}
        else:
            sslopt = {'cert_reqs': ssl.CERT_NONE}
    else:
        sslopt = None
    return uri, {'X-Emby-Token': client.token} if client.token else {}, sslopt


def run(stopped=None):
    from websocket import create_connection

    if stopped is None:
        stopped = threading.Event()
    uri, header, sslopt = connection_options()
    if not uri:
        return

    reconnects = max(0, plexpy.CONFIG.WEBSOCKET_CONNECTION_ATTEMPTS)
    for attempt in range(reconnects + 1):
        if stopped.is_set():
            return
        if attempt and stopped.wait(plexpy.CONFIG.WEBSOCKET_CONNECTION_TIMEOUT):
            return
        try:
            logger.info("Opening Emby WebSocket.")
            ws = create_connection(uri, timeout=plexpy.CONFIG.PMS_TIMEOUT, header=header,
                                   sslopt=sslopt, redirect_limit=0)
        except (OSError, websocket.WebSocketException) as exc:
            logger.debug("Emby WebSocket connect failed (%s).", type(exc).__name__)
            # The scheduler takes over later attempts after initial startup.
            if attempt == 0:
                break
            continue

        try:
            ws.settimeout(None)
            ws.send(json.dumps({'MessageType': 'SessionsStart', 'Data': '0,10000'}))
            with listener_lock:
                if stopped.is_set():
                    return
                plexpy.WEBSOCKET = ws
                plexpy.WS_CONNECTED = True
            logger.info("Tautullby WebSocket :: Ready")
            on_connect()
            activity_pinger.check_active_sessions(ws_request=True)
            while not stopped.is_set():
                process(*receive(ws))
        except (OSError, websocket.WebSocketException) as exc:
            if not stopped.is_set():
                logger.debug("Emby WebSocket disconnected (%s).", type(exc).__name__)
        except Exception:
            logger.exception("Emby WebSocket event processing failed.")
        finally:
            with listener_lock:
                if plexpy.WEBSOCKET is ws:
                    plexpy.WEBSOCKET = None
                    plexpy.WS_CONNECTED = False
            ws.close()

    if not stopped.is_set():
        # The REST monitor keeps recording playback if a proxy blocks WebSockets.
        if plexpy.CONFIG.PMS_TOKEN and activity_pinger.check_active_sessions():
            on_connect()
        else:
            on_disconnect()
    logger.debug("Tautullby WebSocket :: Leaving thread.")



def receive(ws):
    frame = ws.recv_frame()

    if not frame:
        raise websocket.WebSocketException("Not a valid frame %s" % frame)
    elif frame.opcode in opcode_data:
        return frame.opcode, frame.data
    elif frame.opcode == websocket.ABNF.OPCODE_CLOSE:
        ws.send_close()
        raise websocket.WebSocketConnectionClosedException()
    elif frame.opcode == websocket.ABNF.OPCODE_PING:
        # logger.debug("Tautullby WebSocket :: Received ping, sending pong.")
        ws.pong(frame.data)
    elif frame.opcode == websocket.ABNF.OPCODE_PONG:
        receive_pong()

    return None, None


def process(opcode, data):
    if opcode not in opcode_data:
        return False
    try:
        event = json.loads(data)
    except (ValueError, TypeError):
        logger.debug("Ignored invalid JSON from Emby WebSocket.")
        return False
    if not isinstance(event, dict):
        return False

    kind = event.get('MessageType')
    if kind in ('PlaybackStart', 'PlaybackStopped', 'PlaybackProgress', 'Sessions'):
        activity_pinger.check_active_sessions(ws_request=True)
    elif kind == 'LibraryChanged':
        payload = event.get('Data') or {}
        added = payload.get('ItemsAdded') or [] if isinstance(payload, dict) else []
        activity_pinger.check_recently_added(items_added=added)
    elif kind in ('ServerRestarting', 'ServerShuttingDown'):
        close()
    else:
        return False
    return True
