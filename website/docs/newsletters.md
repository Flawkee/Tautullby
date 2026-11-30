---
title: Newsletters
sidebar_position: 6
---

## Set up email and images

Create an Email notification agent with working SMTP settings. Then open **Settings → Newsletter Agents**, add the newsletter you want, and select its email settings and recipients. Use **Preview** to check the report and **Test** to send to the configured test recipient. For a private report, choose a test address belonging to an eligible viewer.

The setup wizard includes three settings that make links and artwork work outside your network.

| Setting | Value |
| --- | --- |
| **Public Tautullby Domain** | The full public app URL, including a path such as `https://example.com/tautullby/` when applicable. Preference links and self-hosted images use it. |
| **Emby Web URL** | The public Emby address recipients should open when they select **View on Emby**. The app can still use a separate internal Emby URL to collect data. |
| **Image Hosting** | **Self-hosted on public domain** is the setup default. Use **Embed posters in newsletters** to include artwork in the email and saved HTML. Embedded posters increase message size. |

Select a custom PNG under **Settings → General → Custom Logo Branding** or in the setup wizard. Use a 256 × 256 PNG up to 64 KiB. It appears in the app and in newly generated newsletters.

## Choose a newsletter

| Newsletter | Delivery |
| --- | --- |
| **Recently Added** | Shares new titles from selected libraries with the configured email recipients. |
| **Most Watched** | Sends a weekly or monthly server report with top titles, movie, series, and episode counts, and watch times. |
| **Your Viewing Recap** | Sends a private weekly, monthly, or yearly report to each eligible viewer. It compares their activity with other active viewers and shows aggregate rankings limited to their library access. |
| **Catch Up on Your Shows** | Sends a weekly list of new unwatched episodes from series the recipient has watched. It checks the current Emby played status and skips episodes previously delivered to that viewer. |

Calendar reports cover the previous complete period in the configured time zone. Set the send time and first day of the week in the agent. Scheduled emails with no results are skipped. Recaps use retained history. Keep at least one complete year of playback history for a full yearly report.

## Manage recipients and subscriptions

To give an Emby user a delivery address or override an address linked through Emby Connect, open their profile, select **Edit user details**, and set **Email for Delivery**. For personalized agents, selected recipients determine eligibility. Each viewer receives their own report.

The **Manage newsletter preferences** link is valid for 30 days and can be used multiple times. Recipients can join or leave any enabled newsletter for which they are eligible. Their selections update the corresponding agent's recipient list in Settings.
