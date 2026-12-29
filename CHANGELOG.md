# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.1.0] - 2026-12-29

### Added

- `SOP_SOURCE=parsely` draws the traffic screen from Parse.ly, with Parse.ly's
  mark: today's views, engaged minutes, and engaged time per view over a chart
  of daily views. It needs a plan with the Parse.ly API. `PARSELY_SITE_ID`,
  `PARSELY_API_SECRET`, and `PARSELY_TIME_ZONE` connect it, `sop check` says
  which are missing, and README.md says where to find them.
- `SOP_VIEW=posts` draws the same figures over the day's five most viewed
  posts. Only Parse.ly has them.
- `SOP_PERIOD=7-days` and `SOP_PERIOD=30-days` make the figures of every
  screen, from WordPress.com and Parse.ly alike, add up the last 7 or 30 days,
  today so far included, and name them at the top right. The chart stays daily,
  and the top posts are those of the period. `--period` does it for one
  command, and `&period=` for one request to `sop serve`.
- The snapshot has `posts`, a list for each period, and its `today`,
  `yesterday`, and each day of its `series` have `engaged_minutes`; all are
  null from WordPress.com. From Parse.ly, `visitors`, `likes`, and `comments`
  are null, so a `sop` that reads Parse.ly's numbers from a `sop serve` needs
  1.1.0 too.

### Changed

- When `sop serve` stops on a setting, its log says to restart it after
  changing that setting: it reads `.env` only when it starts.
- `sop schedule` refuses a screen no push could draw, such as a mistyped
  `SOP_VIEW`, and `sop push` no longer records that as a failed push, which
  `sop check` went on repeating after the setting was right.
- The three headline figures share one size. A figure too long for its column
  used to shrink alone, which left a large site's three on different lines.

## [1.0.0] - 2026-12-16

The first stable release. From here on, a change that breaks a setup, a
setting, or the snapshot's schema bumps the major version.

### Changed

- `sop login` uses Stats on Paper's own WordPress.com app, so setup no
  longer starts with creating one. It is a Native app, which WordPress.com
  asks for no secret. `WPCOM_CLIENT_ID` picks an app of your own instead,
  with `WPCOM_CLIENT_SECRET` if it is a Web app, and `sop check` names the
  app in use. With the shared app, `sop login` refuses a
  `WPCOM_CLIENT_SECRET`, or a `WPCOM_REDIRECT_URI` other than
  `http://localhost:7670/callback`, and says what to change.
- When WordPress.com refuses an app of your own that sent no secret,
  `sop login` says to set `WPCOM_CLIENT_SECRET` if the app's Type is Web.
- To log in over SSH, for example on a Raspberry Pi, the setup docs forward
  port 7670 from the computer whose browser you use, and `sop login` runs as
  usual. `sop login --manual` is for when you can't forward a port.
- When the last `sop push` failed, `sop check` says when and why, and no
  longer ends with `All set`. It clears once a push works, or once
  `SOP_TRMNL_WEBHOOK_URL` changes.

### Fixed

- After the login is revoked on WordPress.com, `sop push` and `sop display`
  fail and say to run `sop login` again. They kept sending the last numbers,
  marked `Refresh delayed`, because WordPress.com answers a revoked token
  with a 400, not a 401.

### Security

- While `sop login` waits, it listens on both of localhost's addresses,
  `127.0.0.1` and `::1`, and only the answer to its own login ends the wait,
  so no other program on the computer can take that login. If another
  program holds the port, it stops before opening the browser.
- SECURITY.md says how to revoke a token, which never expires, and why
  forwarding the port is safer over SSH than `sop login --manual`.
- SECURITY.md says what TRMNL stores, and the polling plugin's guide says how
  to replace the app's secret and the token if they may have leaked: remove
  the app on WordPress.com first, because a new secret or a new connection
  alone leaves the old token working.

## [0.2.1] - 2026-12-14

### Changed

- The 1872×1404 screens, `trmnl-x` and `waveshare-10in3`, show the same
  figures as the 800×480 ones over a taller chart. The row under the chart
  is gone: its second views figure, for yesterday, sat beside today's, and
  its period high and period sales did not say what they measured.

### Fixed

- A site on a mapped domain, set in `WPCOM_SITE` by that domain, is named by
  it on the frame again, not by its internal `*.wordpress.com` address. It
  shows from the next fetch.

## [0.2.0] - 2026-12-10

### Added

- `sop push` draws the screen for your TRMNL model and uploads it to TRMNL's
  Webhook Image plugin (`SOP_TRMNL_WEBHOOK_URL`), with nothing exposed to the
  internet. The `trmnl-bwry` and `trmnl-x` profiles cover the four-colour
  TRMNL OG and the TRMNL X.
- `sop schedule` has the computer run `sop push` every 3 hours, or every 1,
  2, 4, 6, or 12 with `--every`: a launchd job on macOS, which also pushes
  when the Mac wakes after sleeping through a push, or a crontab line on
  Linux. `--remove` stops it, even when a setting in `.env` is wrong. On
  Linux it changes only the crontab line it wrote, and leaves a crontab it
  cannot read untouched.
- `sop check` lists what a TRMNL setup still needs without printing a
  secret, and `AGENTS.md` is a runbook for an AI agent doing that setup with
  someone.
- `trmnl/polling/`, a TRMNL plugin that fetches the stats from WordPress.com
  itself, so no computer has to stay on.
- The store screen leads with today's sales in the store's currency, its
  orders, and conversion, over a chart of daily sales. The JSON carries
  `commerce.sales` and `commerce.currency`.

### Changed

- `SOP_VIEW=commerce` fetches the store's orders and makes `sop login` ask
  for full access to the site, which WordPress.com's orders endpoint needs.
  The traffic screen keeps a stats-only login. Run `sop login` again after
  switching to the store screen.
- `sop login` saves each site's token in `~/.config/sop/token-<site>.json`,
  and finishes by itself when you approve in the browser. It waits at
  `WPCOM_REDIRECT_URI`, now `http://localhost:7670/callback` by default:
  add that URL to your WordPress.com app and run `sop login` again.
- Today is the site's own day, as WordPress.com names it. The snapshot is
  schema 2, with that `date` and the site's `utc_offset`; a `sop` reading
  from another `sop serve` needs the same version.
- Footers give the fetch time and date on the site's clock, such as
  `Updated 14:34 UTC+2 · 27 Jul`, also under "Refresh delayed". No screen
  says TODAY or YESTERDAY.
- `sop display` always fetches before it redraws.
- `SOP_POLL_INTERVAL_SECONDS` must be at most 7200, the age at which the
  screen says "Refresh delayed".
- When the store's data cannot be read, or WordPress.com rejects the login
  of the `sop serve` being read from, `sop` stops and names what to change
  instead of showing old numbers.
- On a Raspberry Pi, only 64-bit Raspberry Pi OS is supported.
- The package's licence is `GPL-2.0-or-later AND OFL-1.1`, for the bundled
  Inter fonts, and the wheel carries `COPYRIGHT.md` and the fonts' licence.

### Removed

- `SOP_COMMERCE`, `WPCOM_SCOPE`, logins for every site at once, and the
  shared `~/.config/sop/token.json`.
- `SOP_TZ`: WordPress.com names the site's day.
- The Liquid templates for TRMNL to poll `sop serve`.
- `all_time` from the snapshot, and the empty `waveshare` extra.

### Fixed

- Each site and source URL has its own snapshot cache, and the store
  screen's is kept apart, so a failed fetch never shows another's numbers.
- A snapshot is not reused past the site's midnight, and a fetch that
  crosses it never charts one day's numbers under another's.
- Text on one-bit panels keeps every stroke, and grey panels draw true
  black.
- `sop display` puts the panel to sleep even when the refresh fails.

### Security

- Pillow 13, urllib3 2.8.0, Werkzeug 3.1.9, and certifi 2026.10.23 are
  locked.
- The install steps create `.env` readable only by you. On an existing
  install, run `chmod 600 .env`.
- `sop serve` never starts Flask's debugger or reloader. Without
  `SOP_SERVE_TOKEN`, it answers only requests addressed to localhost, so a
  web page cannot read the stats by pointing its own name at this computer.
- Errors give WordPress.com's short error code, never the response body.
- With `SOP_SERVE_TOKEN` set, a `sop` reading from another `sop serve`
  refuses an `http://` address outside this network.
- Saving a token no longer changes the permissions of an existing folder.

## [0.1.0] - 2026-09-10

First public release.

### Added

- `sop login`, `sop fetch`, `sop render`, `sop display`, and `sop serve`,
  each usable on its own, with a WordPress.com OAuth login checked against
  the configured site.
- A JSON snapshot that is the same on the wire, in the cache, and between
  two `sop serve` instances.
- Native-size renders for eight Waveshare, Inky Impression, and TRMNL panel
  profiles, in a `stats` view and a `commerce` view of WooCommerce orders.
- TRMNL Liquid layouts, and ETag-aware HTTP routes for the JSON and the PNG.

The Inky and Waveshare adapters had not been run against physical panels.

[Unreleased]: https://github.com/Automattic/stats-on-paper/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/Automattic/stats-on-paper/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Automattic/stats-on-paper/compare/v0.2.1...v1.0.0
[0.2.1]: https://github.com/Automattic/stats-on-paper/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Automattic/stats-on-paper/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Automattic/stats-on-paper/releases/tag/v0.1.0
