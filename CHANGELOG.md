# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `trmnl/polling/` is a TRMNL plugin that asks WordPress.com for the stats
  itself, so no computer has to stay on. TRMNL signs in to WordPress.com
  with the `stats` scope and keeps the token; the person chooses Connect,
  then types their site's address and saves. It draws all four of TRMNL's
  layouts on TRMNL OG and TRMNL X, hung sideways or upright, says what to
  fix when WordPress.com refuses, and carries what a published recipe needs:
  the About text TRMNL shows on the recipe page, with the setup steps, and
  an icon.
- `sop schedule` has the computer run `sop push` every three hours from the
  folder it is run in, or every 1, 2, 4, 6, or 12 hours with `--every`: a
  launchd job on macOS, which also pushes as soon as the Mac wakes after
  sleeping through a push, and a crontab line on Linux.
  `sop schedule --remove` stops it. It replaces the hourly crontab line the
  TRMNL guide used to give.
- `sop login` says which site to choose on WordPress.com before it opens the
  page, which starts on the account's first site, and that ⌘F (Ctrl+F) finds
  it in the open site list.
- `sop push --wait-for-network` first waits up to two minutes for TRMNL to be
  reachable. The schedule uses it, so a push right after waking does
  not fail before Wi-Fi is back.
- `sop check` lists each step of a TRMNL setup as done or missing, with what
  to do next, and never prints a secret. It names the screen a push draws,
  traffic or store. The schedule is one of the steps: `sop check`
  ends with `All set`, and exits with status 0, only once it is in place.
- `WPCOM_SCOPE=site` asks for a login with full access to the one site,
  which WordPress.com requires before it shares a store's orders.
  `SOP_COMMERCE=true` needs it, or a saved login for every site, and
  `sop check` says so.
- `AGENTS.md`, a runbook for an AI agent setting up a TRMNL with someone, and
  a prompt for it in the README.
- `sop push` renders the screen for your TRMNL model and uploads it to TRMNL's
  Webhook Image plugin (`SOP_TRMNL_WEBHOOK_URL`), so a TRMNL shows the same
  design and branding as every other panel without any server being reachable
  from the internet. Each refusal from TRMNL names the setting or step that
  fixes it.
- `trmnl-bwry` and `trmnl-x` profiles for the four-colour TRMNL OG and the
  TRMNL X.

### Changed

- `sop login` waits for WordPress.com at `WPCOM_REDIRECT_URI` and finishes as
  soon as you approve in the browser, with nothing to paste. The default
  redirect URL is now `http://localhost:7670/callback`; an app registered with
  `http://localhost/callback` needs that URL added, or `sop login --manual`.
- `sop login` saves each site's token in its own file,
  `~/.config/sop/token-<site>.json`, so two installs on one computer no longer
  overwrite each other's login. A site with no file of its own still reads
  `~/.config/sop/token.json`; a global token keeps using that file.
- The TRMNL Liquid templates, for polling a public `sop serve`, print when the
  numbers were fetched, switch to "Refresh delayed" after two hours (red on
  colour screens), and size the chart to the space each layout leaves, so
  they fit every TRMNL model in both orientations. They no longer add TRMNL's
  own `view` wrapper and use framework classes instead of inline styles, as
  TRMNL's recipe linter asks.
- `sop display` always fetches before it redraws, as `sop push` does. Run
  hourly, it found the previous run's snapshot fresh to within a second
  about every other time and redrew the last hour's numbers.
- `SOP_POLL_INTERVAL_SECONDS` must be at most 7200. The panel marks numbers
  older than two hours "Refresh delayed", so a longer interval showed that
  warning on schedule.
- The 250×122 footer carries the date with the time, "27 Jul 14:34 UTC+2",
  so a frame left from days ago no longer looks like today's.
- Snapshots no longer carry `all_time`, which was always `null`, and each
  fetch makes one request fewer. The empty `waveshare` extra is gone.
- No panel or TRMNL template says TODAY or YESTERDAY. The footer names the
  site's day, once, and a figure for the day before names that day beside
  it, such as VIEWS 26 JUL on the TRMNL X. A frame still on e-ink after its
  day has ended no longer calls itself today's.
- Footers, the TRMNL templates, `sop push`, and the warning about older
  numbers give the fetch time on the site's clock, such as
  `Updated 14:34 UTC+2 · 27 Jul`, instead of in UTC, which named the day
  before beside today's numbers for part of every day at a site east of UTC.
  The JSON writes `fetched_at` with the site's offset. If you poll
  `sop serve` with the TRMNL templates, paste them in again: the shared
  markup now reads `utc_offset`.
- The marks above the headline figures are gone, and the legend beside the
  chart is the one key to its bars. Every chart names the series it counts,
  the 250×122 sparkline ("30 DAYS · VIEWS") and the half-horizontal TRMNL
  layout ("Daily views") included.
- The store screen (`commerce`) leads, as WooCommerce's own apps do, with
  the day's sales in the store's currency, its orders, and conversion, the
  day's orders per visitor (at most 100%), over a chart of daily sales. It no longer sets
  the day before's orders beside today's, which the chart already shows and
  which, early in the day, made a partial count look like a drop. With
  `SOP_COMMERCE=true`, `sop` also fetches each day's sales and the store's
  currency, which the JSON carries as `commerce.sales` and
  `commerce.currency`. On the TRMNL X its lower row shows today's visitors
  and views, the average order, and the sales over the days the chart drew,
  in place of likes and comments.
- The snapshot is schema 2. It adds the site's `date` that `today` covers
  and the `utc_offset` WordPress.com counts the site's days in, such as
  `+02:00`. A `sop` reading from another `sop serve` needs the same version
  as that server. A cached snapshot from an older version is replaced at the
  next fetch.
- On a Raspberry Pi, `sop` supports 64-bit Raspberry Pi OS only, on a Pi 3
  or later, or a Zero 2 W. 32-bit Pi OS is not supported: PyPI has no wheels
  there for Pillow, NumPy, MarkupSafe, or gpiod, so `uv sync` would have to
  compile them.

### Removed

- `SOP_TZ`. `sop` asks WordPress.com which day it is for the site, so
  nothing needs setting; a `SOP_TZ` line left in `.env` is ignored.

### Fixed

- With `SOP_COMMERCE=true` on a site that has no WooCommerce store, or a
  login that may not read it, `sop` stops and names the setting to change,
  instead of retrying a 503 as an outage and pushing old numbers under
  "Refresh delayed".
- On panels taller for their width than the 800×480 screens, the TRMNL X
  and the 600×400 Inky among them, the headline figures sit under the site
  name as they do at 800×480, instead of lower down, near the chart's
  caption.
- `sop login` shows the address to open by hand as soon as it starts, even
  when its output goes through a pipe, such as an agent running it in the
  background.
- Each site or source URL has its own snapshot cache, so after changing
  `WPCOM_SITE` or `SOP_SOURCE_URL` a failed fetch can no longer show, or push,
  the previous site's numbers. When older numbers are used, the reason is
  logged.
- A "Refresh delayed" footer names the fetch time instead of a relative age,
  which a TRMNL would keep showing long after it stopped being true.
- Grey panels draw ink in true black; on sixteen greys it landed one step
  above.
- `sop render` and `/v1/screen.png` write each panel's PNG at the bit depth its
  palette needs, the same bytes `sop push` uploads.
- A mistyped `SOP_VIEW` is reported before fetching, without the commerce
  hint.
- A `WPCOM_SITE` pasted as an address, such as `https://example.com`, is
  refused with the form it takes. `sop check` called it done, but the
  login's check of the granted site could not match it, and the frame's
  header would read "https".
- A snapshot fetched late in the evening is no longer reused after the
  site's midnight, where it showed the day that had ended under TODAY.
- A fetch that crosses the site's midnight no longer charts the new day's
  first minutes as the latest bar, under the figures of the day that ended,
  and its footer no longer dates the new day's numbers by the day that
  ended.
- An orders answer whose fields are not all names, or a sales figure too
  large for a number, counts as a changed answer, so the cached frame is
  shown, instead of crashing. A cache holding such a figure is replaced by
  the next fetch instead of blocking it.
- A snapshot read from the cache or another `sop serve` whose days disagree,
  such as a fetch time on another day than its figures', or a sales chart
  ending on another day, is refused instead of drawn. So is a UTC offset
  with more than 59 minutes, such as `+05:75`, which was read as `+06:15`.
- A fetch whose answers name another day than the one asked for, such as a
  yesterday that is not the day before, or a visits row after today, fails,
  and the cached frame is shown, instead of drawing one day's numbers under
  another's.
- Today's numbers are for the site's own day, as WordPress.com names it.
  With `SOP_TZ` unset or set to another timezone, they could be for a day
  that had ended, or one that had not begun.
- With `SOP_COMMERCE=true`, a fetch that cannot read the orders fails, so
  the cached snapshot, orders included, is shown with its age instead of a
  fresh one that silently has none. A login refused for orders alone says
  what to change: `WPCOM_SCOPE=site` for a login that reads only stats,
  otherwise a login as one of the store's managers, or `SOP_COMMERCE=false`
  for a site without a store.
- When WordPress.com rejects the login of the machine running `sop serve`,
  it answers 502 with `{"error": "wordpress_login_rejected"}`, and a `sop`
  reading from it stops with a login error instead of showing its cache.
  Both say to restart `sop serve` after `sop login`, since it reads the
  login only when it starts.
- When the fetch of a `sop serve` stops on a setting, such as a store login
  refused for orders, it answers 502 with `{"error": "setup_error"}` instead
  of 500, and a `sop` reading from it stops instead of pushing its cached
  sales every hour. A refused `SOP_SERVE_TOKEN` is reported as that setting,
  not as a WordPress.com login.
- `sop serve` lets a client keep an answer only for what is left of its
  snapshot's freshness, never past the site's midnight, not a whole poll
  interval.
- `sop push` reports a push as sent only when TRMNL acknowledges it; a
  proxy's 200 page no longer counts as delivered.
- Two sites whose names differ only in accents, such as café.example and
  cafè.example, no longer share a snapshot cache or a token file. A
  `WPCOM_SITE` with any character other than a-z, 0-9, `.` and `-` gets a
  new token file name, so run `sop login` once after upgrading.
- On the 250×122 panel, a long provider name from another `sop serve` is
  shortened to fit beside the footer's time instead of printing over it.
- Daily sales bars keep a pixel between days whenever a day is two pixels
  wide, so a long `SOP_SERIES_DAYS` no longer draws a solid block.
- The sales over the days drawn, on the 1872×1404 store screen, are added
  as the decimals they were written in, so ten days of $0.15 show $2, half a
  unit rounding up, not the $1 of the floats' 1.4999999999999998.
- A site whose address is close to the 253-character limit can save its
  cache and token: the temporary file written first has a short name of its
  own.
- Turning `SOP_COMMERCE` on or off starts a separate snapshot cache, so
  `sop serve` never answers a traffic setup with the store's cached sales,
  and a store's fallback is never a snapshot without them.
- A snapshot cache that is not valid UTF-8 is replaced like any other
  damaged cache, instead of stopping every command.
- Text on one-bit panels keeps every stroke. At 9 px, anti-aliased text cut
  to one bit lost some: TODAY lost the T's stem, and 12:34 read 12.34.
- `sop serve` answers a non-ASCII `Authorization` header with 401, not 500,
  and will not start with a non-ASCII `SOP_SERVE_TOKEN`, which no HTTP
  client could send.
- The 1872×1404 detail rail shows "—" instead of a period high and a daily
  average of 0 when there are no days to chart.
- `sop check` no longer says `Ready to push` for a `SOP_SOURCE_URL` that
  `sop push` cannot use: one without `http://` or `https://`, with a port
  that is not a number or a `?` or `#` part, or, with `SOP_SERVE_TOKEN` set,
  an `http://` address outside this network, a host written as a bare number
  included. One with a user name or password is refused without printing
  it. `sop push` now names `SOP_SOURCE_URL`
  for the first instead of failing to connect.
- `sop display` puts the panel to sleep even when the refresh fails or is
  interrupted with Ctrl+C. When a Waveshare panel cannot take the sleep
  command, its power is switched off instead. A panel that does not go to
  sleep after a good refresh is reported as that, not as a failed refresh.

### Security

- `sop check` no longer asks for a WordPress.com app where the saved login
  works without it, such as a machine the token was copied to: only
  `sop login` uses the app.
- `sop check` no longer calls a token file a login when it has lost its
  access token, which `sop push` needs.
- Allow Pillow 13 and lock it, with urllib3 2.8.0, Werkzeug 3.1.9, and
  certifi 2026.10.23, so a locked install gets the patched releases. Pillow 13
  renders every view and profile byte for byte the same as Pillow 12.
- `sop serve` never starts Flask's interactive debugger or reloader, even
  with `FLASK_DEBUG` set in the environment or a `.flaskenv`.
- Saving a token no longer changes the permissions of a folder that already
  exists, such as your home folder when `SOP_TOKEN_PATH` points into it.
- Errors from WordPress.com give its short error code instead of quoting
  the response body, which could reach cron logs or an agent's chat. So
  does a login the browser comes back from with an error, since any page
  can open the callback address with text of its own.
- The install steps create `.env` readable only by you. On an existing
  install, run `chmod 600 .env`.
- With `SOP_SERVE_TOKEN` set, a `sop` reading from another `sop serve`
  refuses an `http://` `SOP_SOURCE_URL` outside this network, where the token
  would cross the internet in plain text. Use `https://`, or the server's
  address on your network: an IP address, `localhost`, or a `.local` name,
  since a name with no dot may reach a public address through the system's
  search domain.

## [0.1.0] - 2026-09-10

First public release.

### Added

- `sop login`, `sop fetch`, `sop render`, `sop display`, and `sop serve`, each
  usable on its own.
- WordPress.com OAuth login with a least-privilege single-site `stats` scope or
  an account-wide `global` scope, and a functional check that the granted token
  can read the configured site.
- A schema-1 JSON snapshot that is the same on the wire, in the cache, and
  between two `sop serve` instances.
- Native-size renders for eight panel profiles: Waveshare 2.13", 4.26", and
  10.3", Inky Impression 4.0" and 7.3" (Spectra 6), the four-colour variants,
  and TRMNL.
- A `stats` view and a `commerce` view (WooCommerce orders).
- Four TRMNL Liquid layouts that render against the real wire payload.
- ETag-aware HTTP routes for the JSON and the PNG.
- A recorded render reference so refactors cannot change a frame unnoticed.

### Known limitations

- The Inky and Waveshare adapters have not been run against physical panels
  from this repository, and the Waveshare driver is not installable from wheels.
- Parse.ly branding is recognised in a snapshot, but there is no Parse.ly fetch
  path yet.

[Unreleased]: https://github.com/Automattic/stats-on-paper/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Automattic/stats-on-paper/releases/tag/v0.1.0
