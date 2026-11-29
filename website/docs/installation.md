---
title: Installation
sidebar_position: 2
---

## Install from source

Clone the project and run it with Python 3.11 or later.

~~~sh
git clone https://github.com/Flawkee/Tautullby.git
cd Tautullby
python3 Tautullby.py
~~~

On Windows, you can use python Tautullby.py or run start.bat. The first time you run Tautullby, open [the setup wizard](http://localhost:8181). Enter the URL and API key for your Emby server and create a Tautullby administrator login.

## Docker

Build the image from the checkout and mount a persistent directory at /config.

~~~sh
docker build -t tautullby .
docker run -d --name tautullby -p 8181:8181 -v tautullby-config:/config tautullby
~~~

The Emby URL must be reachable from inside the container. If Emby runs on the host, use a host address reachable from the container. If Emby runs on the same Docker network, use its network name and port.

## Installers

Check the [project releases](https://github.com/Flawkee/Tautullby/releases) for builds for your platform.

## Using an existing configuration

Stop the old installation and keep a backup of config.ini and tautulli.db. To retain your history and settings, copy them into the Tautullby data directory or point the launcher at that directory using --datadir. In the Emby Server settings, enter the Emby URL and an Emby API key. Your separate Tautullby API keys stay in your configuration, so existing API clients can use the same credentials.

Emby uses its own media and user identifiers. Item and user links in imported playback history may need to be matched to their Emby counterparts.
