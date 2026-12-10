# Architecture

Stats on Paper turns a site's daily stats into a picture an e-ink panel can
show. This document records how the code is arranged and the decisions behind
it, so that a change in one place does not quietly undo a guarantee made in
another.

## The seam

Everything hangs off one data type, `StatsSnapshot`:

```text
WordPress.com API, or another `sop serve`
                 |
                 v
     SnapshotService + snapshot cache
                 |
                 v
           StatsSnapshot
           /            \
          v              v
   pure renderer     public JSON  (GET /v1/stats.json, TRMNL polling, another sop)
          |
          v
         PNG          (GET /v1/screen.png, sop render, sop push to TRMNL)
          |
          v
   optional panel driver  (sop display)
```

The renderer sits below the seam. It never reads environment variables, calls
the network, picks a panel, or touches the cache. That is what lets the whole
picture be tested on a laptop with no credentials and no hardware, and why the
same snapshot draws identically whether it came from the API, the cache, or a
remote server.

## Code map

| Path | Responsibility | Invariant |
| --- | --- | --- |
| `src/sop/models.py` | Frozen snapshot dataclasses; schema-2 serialisation and parsing | Counts and sales are never negative, a day appears once per series, and `commerce.orders` and `commerce.sales` equal the last day of `commerce.series`. |
| `src/sop/client.py` | Thin WordPress.com calls and retry classification | 401 and 403 fail at once, as do WooCommerce's answers for a site without store data, a 503 among them. Timeouts, connection errors, and other 5xx retry three times. |
| `src/sop/service.py` | API-to-model parsing, source selection, cache policy | API quirks stop here. An authentication error, or an answer that holds until a setting changes, never hides behind cached data. |
| `src/sop/cache.py` | `~/.cache/sop/snapshot-<source>.json` | One file per site or source URL, and a store's apart from the same site's traffic, so a site never answers with another's numbers, nor a traffic setup with the store's sales. Written through `files.py`. The cache holds the snapshot, not a rendered frame. |
| `src/sop/auth.py` | WordPress.com OAuth and `~/.config/sop/token-<site>.json` | One token file per site, so two installs never overwrite each other's login; a global token keeps `token.json`. A folder it creates is `0700` and an existing one keeps its permissions; the file is `0600`, with only allow-listed fields persisted. A token is saved only if it can read the configured site. `sop login` listens at the registered `WPCOM_REDIRECT_URI`, so approving in the browser finishes it with nothing to paste. |
| `src/sop/files.py` | Writing the cache and the token file | A file is replaced whole or not at all: written to a `0600` temp file beside it, fsynced, then atomically renamed over it. |
| `src/sop/config.py` | `.env` and environment parsing | The renderer never imports it. Values are validated once, and errors name the variable to set. |
| `src/sop/render/layout.py` | The compact and large layouts for every view | `render(snapshot, profile, view=, now=)` is pure. `VIEWS` maps a name to its two bodies. |
| `src/sop/render/chart.py` | Shared chart frame, paired and single-series bars, legend, sparkline | Zero baseline, one pixel minimum for any positive count, sales counted in whole units, series windowed rather than overdrawn. |
| `src/sop/render/palette.py` | Panel sizes, physical palettes, output modes, layout inks | `PanelProfile.kind` is the single source of truth for ink policy and quantisation. A profile proves rendering, not a driver. |
| `src/sop/render/output.py` | RGB canvas to panel palette, and the panel's PNG format | Output never contains a colour the panel cannot show. `render`, `serve`, and `push` write a panel's PNG through one encoder, at the bit depth its palette needs. |
| `src/sop/render/assets.py` | Bundled fonts and provider marks | Loaded once and cached. Font files are the only disk I/O in a render. |
| `src/sop/render/text.py`, `format.py` | Measuring, fitting, and formatting | Geometry and strings only, no drawing decisions. |
| `src/sop/panels/` | Optional device adapters | Importing `sop` never needs GPIO or a vendor library. A failed refresh leaves the previous frame on the panel. |
| `src/sop/http_service.py` | `/v1/stats.json` and `/v1/screen.png` | A non-loopback bind without `SOP_SERVE_TOKEN` is refused by the CLI. |
| `src/sop/trmnl.py` | Uploading a frame to a TRMNL Webhook Image plugin | Only a profile in `TRMNL_PANELS` is uploaded. Only a 2xx without an error body counts as delivered, and redirects are never followed. The webhook URL is a credential: `https` only, never in a message, a chained exception, or a urllib3 log line. A scheduled push first waits up to two minutes for TRMNL to be reachable, because a Mac runs the hour it slept through before Wi-Fi is back. |
| `src/sop/check.py` | `sop check`: what a TRMNL setup still needs | Reports each step as done or missing with the next action, and never prints a credential, so a person or an AI agent can verify a setup without reading `.env`. |
| `src/sop/schedule.py` | `sop schedule`: `sop push` every 1, 2, 3, 4, 6, or 12 hours, 3 by default | One schedule per computer user: a launchd job on macOS, which runs a push the Mac slept through once it wakes, or a crontab line on Linux. The intervals divide the day, so pushes fall at the same times every day. Other cron jobs are left alone. Folders a job cannot run from (macOS's Documents, Desktop, Downloads; a path cron cannot quote) are refused before anything is written. Tests never call the real `launchctl` or `crontab`. |
| `src/sop/cli.py` | `login`, `check`, `fetch`, `push`, `schedule`, `render`, `display`, `serve` | Each command is useful alone. Only `display` needs hardware. |
| `AGENTS.md` | The runbook an AI agent follows to set up a TRMNL with someone | The person does every account step; secrets go into `.env` by their hand, and progress is read from `sop check`. |
| `trmnl/` | Liquid layouts for a TRMNL private plugin | Every variable a template reads is proved to exist in `to_public_json()` by `tests/test_trmnl_templates.py`, which also holds the markup to two of TRMNL's recipe lint rules. |
| `trmnl/polling/` | A TRMNL plugin that polls WordPress.com itself, signed in through TRMNL | The token is TRMNL's, from its WordPress.com connection with the `stats` scope; no template, file, or form field holds one. `tests/test_trmnl_polling.py` renders all four layouts against the variables TRMNL hands the markup, with a strict Liquid engine, and holds them to TRMNL's recipe lint rules. |
| `tests/fixtures/render-hashes.json` | One hash per view and profile | The guard for refactors. Re-record only for an intended visual change, in the same commit as that change, so every commit passes. |

## The snapshot

Schema 2 carries: `schema`, `site` (`id`, `name`, `url`), `fetched_at`, the
site's `date` that `today` covers and the `utc_offset` WordPress.com counts
the site's days in (such as `+02:00`), `today` and `yesterday` totals
(`views`, `visitors`, `likes`, `comments`), a sorted daily `series` of views
and visitors, optional `commerce` (today's `orders` and `sales`, the store's
three-letter `currency`, and a daily `series` of both), and the provider
`source`. Schema 1 had neither `date` nor `utc_offset`, so it is refused
rather than guessed at.

`to_public_json()` adds `age_seconds` at serialisation time and keeps `schema`
as the first key. The payload stays at the root level on purpose: TRMNL reads
root keys as template variables, and a second `sop serve` reads the same
document back with `snapshot_from_public_json()`. The reader holds a cache or
another server to the rules the fetch keeps: `fetched_at` falls on `date` on
the site's clock, no series day comes after it, and the sales chart ends on
it. A snapshot that breaks one would print one day's numbers under another's
date, so it is refused.

`fetched_at` is the time the fetch started, not a provider timestamp. It is
written on the site's clock, `utc_offset` from UTC, so a TRMNL template can
print it as it is. It is what the "Updated 14:34 UTC+2" footer and the
two-hour "Refresh delayed" warning are computed from, so a stale snapshot
served after a failure must keep its original value.

The parser is strict where a wrong value would draw a lie (negative counts,
repeated dates, a schema it does not know, today's orders or sales
disagreeing with the series, a currency that is not a three-letter code) and
tolerant elsewhere (extra keys, any `source` string). An
unknown source renders with neutral branding.

## WordPress.com

| Purpose | Request |
| --- | --- |
| Today and yesterday | `GET /rest/v1.1/sites/{site}/stats/summary?period=day&num=1&date=YYYY-MM-DD`, once per day |
| Daily trend | `GET /rest/v1/sites/{site}/stats/visits?unit=day&quantity=N&date=YYYY-MM-DD&stat_fields=views,visitors` |
| Orders (optional) | `GET /wpcom/v2/sites/{site}/stats/orders?unit=day&quantity=N&date=YYYY-MM-DD&stat_fields=orders,total_sales,currency` |

Things learned against the live API that the code depends on:

- The visits endpoint must stay on API v1. Version 1.1 rejects tokens that
  carry only the `stats` scope. Its periods are plain `YYYY-MM-DD`.
- Every call after the first summary is pinned to the day that summary
  returned: yesterday's summary asks for the day before it, and the visits and
  orders series end on it. The visits series ends on its `date`, that day
  included (read in `wp-content/mu-plugins/stats.php`, though the docs say
  "earlier than"), so a fetch that crosses the site's midnight cannot chart
  the next day under this day's figures. An answer that names another day,
  a yesterday that is not the day before or a visits row after the day,
  fails the fetch, so the cached frame is shown instead.
- The summary reply carries a root-level `utc_offset` beside `date` and the
  counts.
- `GET /sites/{site}` needs the `sites` scope, which a `stats` token does not
  have. Site identity comes from the token response instead (`blog_id`,
  `blog_url`), falling back to the configured domain for mapped domains.
- The authorisation screen can grant a different blog than the one requested.
  `sop login` checks the granted blog textually, then functionally by probing
  the stats summary endpoint, and refuses to save a token that cannot read the
  configured site. It records `verified_site` in the token file so later runs
  stay offline.
- A `global` scope token has `blog_id: 0` and `blog_url: null`, and reads any
  site the account can see. `site.id` is then `null` in the JSON.
- The all-time endpoint (`GET /rest/v1.1/sites/{site}/stats`) is not called.
  Its response has no `likes` key in practice, nothing draws an all-time
  total, and an outage there would have held back the daily numbers.
- With `SOP_COMMERCE=true`, any orders failure fails the whole fetch, and the
  last snapshot is used with its own age: a fresh snapshot never silently
  lacks the orders it was asked for. A 401 or 403 on this call alone is not
  a dead login, since the stats calls just worked with it: it is a login
  that reads only stats, or, with `WPCOM_SCOPE=site`, one the store does not
  let read its orders. That holds until the login changes, so it stops the
  command with an error naming the login to make and `SOP_COMMERCE`,
  without falling back to the cache.
- The orders route is a wpcom/v2 route that declares no scope, and
  WordPress.com then requires `global`, so it refuses a `stats` token with a
  403 (read in `rest-api-plugins/centralized/auth.php`). A token with no
  scope, which WordPress.com grants for the one site picked, passes;
  `WPCOM_SCOPE=site` asks for that. Only orders need it, so `stats` stays
  the default.
- WooCommerce's stats answer a site with no store data, or none the login may
  read, with codes of their own: `woocommerce_unauthorized_access` (400) and
  `woocommerce_stats_error` (503). Those are answers, not outages, so they
  are not retried, and like the 403 they stop the command without the cache.
  The 503 comes after WooCommerce's permission check, so its error names
  `SOP_COMMERCE` and Jetpack; the 400's also names the login a store needs.
  Error codes are read from `error` in the v1 APIs and `code` in wpcom/v2;
  nothing else in an error body is passed on.
- The orders endpoint has not been captured live; its shape comes from the
  server's source. There, `total_sales` is what the day's orders came to,
  tax and shipping included, the same orders `orders` counts. `gross_sales`
  subtracts refunds on the day they are paid, so a refund of an older order
  can take a day below zero; `sop` asks for `total_sales`. Every row carries
  the store's one `currency`.

"Today" is the day WordPress.com names. The first summary is asked for with no
`date`, so WordPress.com answers for the site's own today and returns that day
in `date`, with `utc_offset` beside it (the endpoint's source has returned
both since July 2026). Yesterday and the orders are then asked for by those
dates. No setting on this side can pick the wrong day, and a reply without
either field fails the fetch. The offset also marks the site's midnight, after
which a cached snapshot is not reused.

## Refresh and caching

`SnapshotService.get_snapshot(max_age)` returns the cached snapshot if it is
younger than `max_age` and its `date` is still the site's day by its own
`utc_offset`, otherwise fetches; ten minutes after midnight, a snapshot from 23:50 holds
the day that just ended. `fetch`, `push`, and `display` ask for zero age:
the last two change a screen, and run hourly they would otherwise find the
previous run's snapshot fresh to within a second about every other time.
`render` and the HTTP routes use `SOP_POLL_INTERVAL_SECONDS`, an hour by
default. The figures are daily totals, so there is nothing to gain from
polling faster. The twenty-odd seconds an e-ink panel takes to redraw is a
physical refresh duration, not a polling cadence.

When a fetch fails and a cached snapshot exists, the cached one is returned
with its timestamp untouched, so the panel shows an honest age, and the
reason is logged. Each site or source URL has its own cache file, so after
changing `WPCOM_SITE` a failed first fetch has nothing to fall back on rather
than another site's numbers. A store's snapshot, fetched with
`SOP_COMMERCE=true`, has its own file beside the site's traffic one, so the
store's fallback always has its sales and a traffic setup never serves them.
The one
exception is authentication: a 401 or 403 always surfaces, because the
operator has to know the token is dead. A cache file the current build cannot
parse is logged and treated as absent; the next successful fetch replaces it.
A fetch whose snapshot cannot be written, on a full or read-only disk, fails
the command and names the cache path.

Nothing in the code runs on a timer. `sop schedule` asks launchd or cron to
run `sop push` every few hours, three by default; for `display` and `serve`,
a cron job, systemd
timer, or a TRMNL polling the server supplies the cadence.

## Serving

`sop serve` exposes the JSON and a PNG for any profile and view. With
`SOP_SERVE_TOKEN` set, both routes require an exact `Authorization: Bearer`
header, compared in constant time. Responses are `private`, with a `max-age`
of what is left of the snapshot's freshness (never past the site's midnight,
and 0 once it is stale), and send a SHA-256 ETag, so a client can skip an identical frame with
`If-None-Match`. The JSON ETag changes as `age_seconds` ticks, so it is not a
snapshot-content tag.

When WordPress.com rejects the server's own token, both routes answer 502
with `{"error": "wordpress_login_rejected"}`. A `sop` reading from it turns
that back into an authentication error, so a dead login is never hidden
behind the reader's cache, one hop away. `sop serve` reads its login only when
it starts, so both messages say to restart it after `sop login`.
When its fetch stops on a setting instead, such as a store login refused for
orders, they answer 502 with `{"error": "setup_error"}` and the server's log
names the setting. A reader stops too, with an error that points to that log,
and a refused `SOP_SERVE_TOKEN` is such a setting, not a login, so a `sop
serve` reading from another passes it on as one.

`SOP_SOURCE=url` points one instance at another's `/v1/stats.json` and reuses
`SOP_SERVE_TOKEN` as the outbound credential. That is fine for one hop between
two machines you own. It is Flask's development server; put an HTTPS proxy in
front of it before anything outside localhost can reach it. With a token set,
a reader refuses an `http://` `SOP_SOURCE_URL` unless its host is on this
network: an address that is not global (loopback, private, link-local, or
carrier-grade NAT such as Tailscale's), `localhost`, or a `.local` name. A
name with no dot is refused, since the system may add its search domain and
reach a public address.

## Pushing to TRMNL

`sop push` renders a fresh snapshot for a TRMNL model's profile and uploads
the PNG to TRMNL's Webhook Image plugin. TRMNL passes the image to the device
untouched, so the TRMNL shows the same frame as every other panel, branding
included, and nothing has to accept a connection from the internet.

Because nothing resizes or recolours the upload, `sop push` needs `SOP_PANEL`
or `--panel` set to one of the three profiles that match a TRMNL screen:
`trmnl` (OG, 1-bit), `trmnl-bwry` (OG with red and yellow), and `trmnl-x`
(1872×1404, sixteen greys). It checks that, the webhook URL, and the view
before reading a token or making a request. The four-colour OG's firmware maps
each pixel's RGB value to an ink with its own rule rather than reading palette
indices; `tests/test_trmnl_push.py` runs that rule over the profile's colours.
TRMNL's own server sends the OG family 1- and 2-bit PNGs, so `encode_png`
writes the fewest bits per pixel the profile's palette needs; the frames come
to about 4 KB for the OGs and 35 KB for the X, against limits of 90 KB and
750 KB.

An upload counts as delivered only on a 2xx whose body reports no error.
Redirects are not followed, because `requests` would turn the POST into a GET
of some page and report success, or carry the picture to another host. TRMNL
accepts about 12 uploads an hour per plugin; each refusal is translated into
the setting or step that fixes it, and TRMNL's own text is never repeated,
because it may quote the URL.

When pushes stop, TRMNL keeps showing the last picture, so the footer names
the fetch time even when it says "Refresh delayed": a relative "3 hr old"
would still say so days later. Every footer carries the date as well as the
time, the 250x122 one too, since no headline carries one.
When a fetch fails and an older snapshot is
pushed instead, the reason is logged, so the schedule's log says why.

The `trmnl/` Liquid templates are a separate, simpler design for TRMNL to draw
from `/v1/stats.json` when someone polls a public `sop serve`. They print the
fetch time cut from `fetched_at` with `slice`, so neither Liquid engine's date
handling can shift it off the site's clock, name that clock from `utc_offset`
as the PNG footer does, and decide "Refresh delayed" from `age_seconds`
against the renderer's two-hour threshold.

## Rendering

| Profile | Canvas | Palette | Driver |
| --- | ---: | --- | --- |
| `waveshare-2in13` | 250×122 | black/white | none |
| `waveshare-2in13-four-color` | 250×122 | black/white/red/yellow | none |
| `impression-4in0` | 600×400 | Spectra 6 | Inky adapter, untested on hardware |
| `waveshare-4in26` | 800×480 | black/white | adapter present, vendor driver not on PyPI |
| `waveshare-4in26-four-color` | 800×480 | black/white/red/yellow | none |
| `impression-7in3` | 800×480 | Spectra 6 | Inky adapter, untested on hardware |
| `waveshare-10in3` | 1872×1404 | four grey levels | none |
| `trmnl` | 800×480 | black/white | TRMNL OG via `sop push`, untested on a device |
| `trmnl-bwry` | 800×480 | black/white/red/yellow | TRMNL OG (B/W/R/Y) via `sop push`, shown on a device |
| `trmnl-x` | 1872×1404 | sixteen grey levels | TRMNL X via `sop push`, untested on a device |

Layouts: panels 160 pixels tall or less get the compact layout (one hero
number, a sparkline, one secondary number). Larger panels get three aligned
headline numbers over a grouped bar chart of views and visitors, and the
1872×1404 panel adds a detail rail. Its high, average, and day count cover
only the days the chart actually drew, and show "—" rather than a measured
zero when it drew none; for WordPress.com, yesterday's views and today's likes
and comments take three of its four cells. The store view leads, as
WooCommerce's own apps do, with today's sales, its orders, and conversion,
over a chart of daily sales. Conversion is orders over visitors, which counts
a visitor who ordered twice twice, so it is not the share of visitors who
ordered; it is stopped at 100% as WooCommerce's apps stop it, since a
renewal or an order taken by hand can outnumber the visitors counted. The
compact layout keeps sales over their trend and orders. On the 1872×1404 panel
its rail holds today's visitors and views, which the store screen otherwise
leaves out, the average order today, and the sales over the days the chart
drew. An amount is whole units of the store's currency, half a unit rounding
up, after its symbol for USD, EUR, GBP, and JPY. Any other currency is written
by its code, so a dollar sign never stands for dollars the reader did not
mean: in the figure's label ("SALES · CHF" over "546"), where its four
characters cost the figure none of its size, and before each axis label
("CHF 400"). The rows above a large chart are spaced in the units of their
type, not as fractions of the panel's height, so a panel taller for its width
gives the extra height to the chart.

No frame says TODAY or YESTERDAY: e-ink keeps the last frame when the schedule
stops. The site's day is named in the footer, which tells the fetch time on
the site's clock, so its date is the day the figures cover; no headline names
it. A chart labels its first and last days on its axis, and the last is that
day too. A figure for another day names that day beside it ("VIEWS 26 JUL" on
the 1872×1404 rail).
The TRMNL templates follow the same rule. Every chart names what its bars
count beside it, in its caption or its legend, and that is the only key: the
headline figures are a label over a value.

Charts tell the truth about counts. The axis starts at zero, because a
floating baseline turns an ordinary week into a collapse and a recovery. A
positive count always draws at least one pixel. Sales are drawn in whole
units, as they are written, so a day under half a unit draws as none. A
series longer than the plot is windowed to the most recent days that fit, and
the caption names exactly that window. Views are solid bars and visitors are striped bars, so a one-bit
panel can still tell them apart, and a legend names both.

Colour is never the only cue. Mono uses black. Four-colour panels use yellow
for structure and reserve red for the delayed-refresh warning. Spectra panels
use the provider's green for views and blue for visitors. An unknown provider
gets neutral ink rather than Jetpack's green. Grey panels draw ink in true
black: on a sixteen-grey palette the layout's near-black would otherwise land
one step above it.

On the sparse palettes, anti-aliasing is a correctness problem: a grey pixel
sits nearer red than black, and on one bit a blended edge is cut at half ink,
which at 9 px takes whole strokes with it. Text there is drawn aliased and the logo's edge
alpha is snapped, so quantisation is a single nearest-colour pass with no
repair loop. Text is laid out with Pillow's basic engine rather than libraqm,
which not every Pillow wheel bundles, so a frame is byte-identical on every
interpreter and platform. `output.pixel_values` bridges Pillow 11's
`getdata()` and Pillow 12.1's `get_flattened_data()`; keep both paths.

The Inky driver does not read palette indices. pimoroni/inky's `set_image`
converts a P-mode frame back to RGB and maps each pixel to the nearest of the
panel's own inks, so the order of a profile's `colors` does not matter there.

## Hardware status

A TRMNL OG (B/W/R/Y) has shown a `trmnl-bwry` frame uploaded by `sop push`;
the other two TRMNL models have not been tried. No panel has been driven
directly from this repository yet. The Inky adapter exists; on a Pi its
`inky` extra builds `spidev` from source, the one dependency without an
`aarch64` wheel. The Waveshare 4.26" driver is not published on PyPI at
all. Both adapters raise a clear error naming the next step. Treat `sop
display` as experimental until this section changes.

## Guardrails

- Never invent an endpoint field or coerce an unknown response into zero.
  Failing loudly beats publishing a plausible lie.
- Never rewrite `fetched_at` when serving cached data after a failure.
- Never work out the site's day on this side, and never draw it as TODAY:
  WordPress.com names it, and `utc_offset` puts the footer on its clock.
- Never hide a 401 or 403 behind the cache.
- Never let the renderer read configuration, the network, or hardware.
- Never make importing `sop` require GPIO or a vendor driver.
- Never clear an e-ink panel as part of error handling.
- Never claim a render profile as hardware support.
- Never log or commit tokens, client secrets, raw API responses, or real
  site data in fixtures.
- Keep `schema` the first key and the payload at the root level.
- Keep the fonts, raster logos, and `py.typed` in the wheel.

## Decisions not to reopen

- The repository is public, the default branch is `main`.
- Base runtime dependencies are Flask, Pillow, python-dotenv, and requests.
  No pandas, Matplotlib, browser renderer, or validation framework.
- On a Raspberry Pi the target is 64-bit Raspberry Pi OS (`aarch64`).
  Everything, extras included, must install from prebuilt `aarch64` wheels,
  except `spidev`, which the `inky` extra builds from source. 32-bit Pi OS
  (`armv6l`, `armv7l`) is not supported: PyPI has no wheels there for
  Pillow, NumPy, MarkupSafe, or gpiod.
- No `omni-epd`: it is git-only, lacks the Waveshare 4.26", and the `Panel`
  protocol already is the abstraction it would provide.
- The default poll interval is an hour. Views are `stats` and `commerce`; the
  variable is `SOP_VIEW`, not "mode", which already means PIL output mode.
- Only some sites are stores, so the screen is the person's choice, asked at
  setup and shown by `sop check`. It is never guessed from the orders
  request: a bad hour there would flip the screen.
- `commerce.orders` and `commerce.sales` stay on the wire beside
  `commerce.series`: the TRMNL templates read the orders, and both of
  today's figures are read the same way.
- A TRMNL gets the rendered PNG through the Webhook Image plugin, so it shows
  the same design and branding as every other panel and no one has to expose
  a server. The Liquid templates stay for polling a public `sop serve`.
- The polling plugin in `trmnl/polling/` is the other way onto a TRMNL: TRMNL
  fetches WordPress.com and draws the screen from Liquid, so nothing of the
  person's has to stay on. TRMNL's framework draws it, not `sop`'s renderer,
  so its tests check the numbers and the layout rules, not pixels.
- Parse.ly is recognised in a snapshot and gets its own mark, but there is no
  Parse.ly fetch path. A future adapter needs a capability-aware contract,
  not Jetpack's likes and comments wearing a Parse.ly logo.
