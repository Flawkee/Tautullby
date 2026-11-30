# Tautullby

Tautullby is a detached fork of [Tautulli](https://github.com/Tautulli/Tautulli) adapted for Emby Server. It keeps the familiar interface and API while tracking Emby playback, watch history, and recently added media. Use it to see who’s watching, review activity by user or library, and send notifications and newsletters.

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/Y4R82BKJBP)

## Quick start

1. Create a dedicated API key in the Emby Server dashboard under **API Keys**.
2. Clone the repository and start Tautullby.

   ~~~sh
   git clone https://github.com/Flawkee/Tautullby.git
   cd Tautullby
   python3 Tautullby.py
   ~~~

3. Open [Tautullby](http://localhost:8181) and finish the setup wizard. Use the Emby base URL as seen from the machine running Tautullby, such as http://localhost:8096 on the same host.
4. Start playback in Emby to see the session under **Activity**.

Paused sessions are hidden from Activity after 30 minutes at the same playback position. They reappear when playback resumes, and the pause is excluded from watch time.

See the [installation guide](website/docs/installation.md) for existing installations.

## Docker

Save this as `compose.yaml` and run `docker compose up -d`.

```yaml
services:
  tautullby:
    image: ghcr.io/flawkee/tautullby:latest
    restart: unless-stopped
    ports:
      - "8181:8181"
    volumes:
      - tautullby-config:/config
    extra_hosts:
      - "host.docker.internal:host-gateway"

volumes:
  tautullby-config:
```

1. Run `docker compose logs tautullby` to find the generated setup username and password.
2. Open [Tautullby on port 8181](http://localhost:8181) and enter your Emby server URL and API key. Use `http://host.docker.internal:8096` when Emby runs on the Docker host. Use its LAN address or a service name on a shared Docker network when it runs elsewhere.
3. Keep the `/config` volume. It holds your settings, history, and other app data across container updates.

Environment variables are optional. Set `TZ` to your time zone, such as `Asia/Jerusalem`. If you replace the named volume with a bind mount like `./config:/config`, set `PUID` and `PGID` to the directory owner's UID and GID as needed. Both default to `1000`.

| Channel | Latest image tag | Pin to a release |
| --- | --- | --- |
| Stable | `latest` | `<full-version>` |
| Nightly | `nightly-latest` | `<full-version>-nightly` |

Run `docker compose pull` and then `docker compose up -d` to update. If GitHub Container Registry requires authentication, run `docker login ghcr.io` with a GitHub token that can read the package.

## Newsletters

Add a newsletter under **Settings → Newsletter Agents**. Choose its send time and time zone. Weekly, monthly, and yearly reports cover the previous complete period.

- **Recently Added** shares new titles from selected Emby libraries with the configured email recipients.
- **Most Watched** goes to the addresses in the email configuration and ranks movies and series by unique viewers, then play count.
- **Your Viewing Recap** sends each eligible Emby viewer a private breakdown of their watch history. Recaps compare their activity with the average of other active viewers when at least two are available. Server rankings respect the viewer’s library access.
- **Catch Up on Your Shows** is weekly. It uses the series the viewer has watched, checks the latest played status in Emby, and remembers episodes that were successfully emailed.

Counts use the configured watched threshold. Watch time includes recorded partial plays and excludes paused time. Recaps draw from retained playback history, so keep at least one complete year for a full yearly recap. Playback records remain available until removed through the history controls.

In the setup wizard, set **Public Tautullby Domain** to the URL recipients can reach, including any public path such as `https://example.com/tautullby/`. Set **Emby Web URL** to the public address recipients should open from media links. The wizard defaults to self-hosted poster images. Select **Embed posters in newsletters** under **Settings → 3rd Party APIs → Image Hosting** to include posters directly in saved HTML and emails.

Use **Edit user details → Email for Delivery** on a user profile to supply an address or override their Emby Connect email. Recipients can use the link in a newsletter to join or leave any enabled email newsletter they’re eligible for. Subscription changes update that agent’s recipient list.

## Integrations

Tautullby keeps the existing `/api/v2` endpoint, API commands, and response field names for integrations. The compatibility fields carry Emby item and user IDs. Sign in with your Emby Server username and password. Tautullby can use a linked Emby Connect email address when Emby provides one.

Emby client notifications use messages to connected clients that support them. The GeoIP endpoint is retained for compatibility and has no Emby data source. Playback preview images require thumbnails generated by Emby.

See [API.md](API.md) for the API reference, or [open an issue](https://github.com/Flawkee/Tautullby/issues) for Tautullby support.

See [Releasing Tautullby](RELEASING.md) for the staging and production release process.

## License and attribution

Credit for the original project goes to the Tautulli contributors. Tautullby is distributed under the [GNU General Public License v3.0](LICENSE).
