---
title: Installation
sidebar_position: 2
---

## Docker

### Pick an image tag

Images are published to [Docker Hub](https://hub.docker.com/r/flawkeee/tautullby/tags) and GitHub Container Registry as `ghcr.io/flawkee/tautullby`. The Docker Hub account is spelled `flawkeee`.

| Use case | Tag | Example image |
| --- | --- | --- |
| Track stable releases from `main` | `latest` | `flawkeee/tautullby:latest` |
| Track staging releases from `nightly` | `nightly-latest` | `flawkeee/tautullby:nightly-latest` |
| Pin a stable release | `YYYY.MMDD.BBBB` | `flawkeee/tautullby:YYYY.MMDD.BBBB` |
| Pin a nightly release | `YYYY.MMDD.BBBB-nightly` | `flawkeee/tautullby:2026.1130.2019-nightly` |

Use a tag listed on Docker Hub. For a pinned deployment, replace the version pattern with a published version. Each channel's moving tag is created with its first release and advances with subsequent releases. The examples below use `nightly-latest`. Switch to `latest` when you want the stable channel and that tag is available.

### Option A: Docker Compose

Create a folder for this deployment and save the following as `compose.yaml`.

~~~yaml
services:
  tautullby:
    image: flawkeee/tautullby:nightly-latest
    restart: unless-stopped
    ports:
      - "8181:8181"
    extra_hosts:
      - "host.docker.internal:host-gateway"
    volumes:
      - tautullby-config:/config

volumes:
  tautullby-config:
    name: tautullby-config
~~~

Run these commands in the folder containing `compose.yaml`.

~~~sh
docker compose up -d
docker compose logs tautullby
~~~

### Option B: Docker CLI

Run the following as one command. It creates the same named data volume as the Compose example. Use one deployment method per container.

~~~sh
docker run -d --name tautullby --restart unless-stopped -p 8181:8181 --add-host host.docker.internal:host-gateway --mount source=tautullby-config,target=/config flawkeee/tautullby:nightly-latest
docker logs tautullby
~~~

### Finish setup

1. Find the generated `tautullby` username and password in the startup log from the preceding commands.
2. Open [http://localhost:8181](http://localhost:8181). From another device, use the Docker host's IP address and port 8181.
3. In Emby, create a dedicated API key in the server dashboard under **API Keys**. Enter it and the Emby URL in the setup wizard.

| Where Emby runs | Example Emby URL |
| --- | --- |
| Directly on the Docker host | `http://host.docker.internal:8096` |
| In another container on the same Docker network | `http://emby:8096`, using the service name |
| On another machine | `http://192.168.1.10:8096`, using its LAN address |

Inside the container, `localhost` refers to Tautullby itself. For newsletter links and posters, enter the addresses recipients can reach in **Emby Web URL** and **Public Tautullby Domain**. See [Newsletters](./newsletters.md).

If Tautullby cannot reach Emby on the host, confirm Emby listens on an interface reachable from Docker and that the host firewall allows port 8096 from the container.

### Ports, storage, and environment variables

- **Port**. If host port 8181 is busy, change the left side of the mapping to a free port such as `8282:8181`. Open port 8282 in your browser.
- **Storage**. Keep a writable volume at `/config`. It contains your configuration, database, branding, and default backups. The named volume is sufficient for most installs. To store data in a specific host folder, replace `tautullby-config:/config` with `./config:/config` in Compose, or use `--mount type=bind,source=/absolute/path,target=/config` with `docker run`.
- **Environment**. The defaults are enough to start. Set optional values under `environment:` in Compose or with `-e NAME=value` in `docker run`.

| Variable | Default | When to set it |
| --- | --- | --- |
| `TZ` | `UTC` | Set the container time zone, for example `Asia/Jerusalem`. |
| `PUID` | `1000` | Set the numeric host user ID that should own files in a bind-mounted data folder. |
| `PGID` | `1000` | Set the numeric host group ID that should own those files. |

### Update the container

**Compose**. Run `docker compose pull` and `docker compose up -d` from the deployment folder. To change channels or pinned versions, update `image:` first.

**Docker CLI**. Pull the desired image with `docker pull flawkeee/tautullby:nightly-latest`, stop the container with `docker stop tautullby`, run `docker rm tautullby`, and run the original `docker run` command with the desired tag and the same volume. Removing the container keeps the named volume. Removing the volume erases its data.

## Install from source

Install Python 3.11 or later, then run the following commands.

~~~sh
git clone https://github.com/Flawkee/Tautullby.git
cd Tautullby
python3 Tautullby.py
~~~

On Windows, use `python Tautullby.py`. The startup log provides your first setup credentials. Open port 8181, sign in, and enter your Emby URL and API key. For unreleased changes, clone with `git clone --branch nightly https://github.com/Flawkee/Tautullby.git`.

## Add more Emby servers

The setup wizard connects your first Emby server. After setup, open **Settings → Emby Instances** and select **Add Emby instance**. Use the URL Tautullby can reach and a dedicated API key for that server. [Multiple Emby instances](./emby-instances.md)

## Upgrading an existing installation

Stop Tautullby and back up its data directory and any separate configuration file. Upgrade using the same installation method and keep the same Docker volume or custom `--datadir` and `--config` arguments. The first start moves the previous database to `tautullby.db`, preserves settings and history, and renames the app's logs and scheduled backups. Installers that use the default system data directory move it to `Tautullby` automatically. The `.upgrade-backup` folder holds the previous database and configuration for recovery. To roll back, reinstall the older release and restore the full backup to its original location before starting it.

The multi-instance upgrade registers your existing Emby server as the default and keeps its history and configuration. [Multi-instance data and backups](./emby-instances.md#data-and-backups)

## Installers

Use [GitHub Releases](https://github.com/Flawkee/Tautullby/releases) to find the Windows, macOS, and Flatpak builds for your channel and architecture. Releases tagged `-nightly` are staging builds.

## Using an existing configuration

Stop the previous installation and back up its data directory before moving it. Copy the full data directory to the new installation or launch from source with `--datadir` pointing to it. For multi-instance installations, the data directory includes `emby-instances.json` and the `instances/` folder alongside `config.ini` and `tautullby.db`. After starting Tautullby, verify the server URLs and API keys under **Settings → Emby Instances**.
