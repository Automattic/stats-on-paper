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
   pure renderer     public JSON  (GET /v1/stats.json, another sop)
          |
          v
         PNG          (GET /v1/screen.png, sop render, sop push to TRMNL)
          |
          v
   optional panel driver  (sop display)
```

The renderer sits below the seam. It never reads environment variables, calls
the network, picks a panel, or touches the cache. So the whole picture can be
tested on a laptop with no credentials or hardware, and a snapshot draws the
same whether it came from the API, the cache, or another server.

## Code map

| Path | Responsibility | Invariant |
| --- | --- | --- |
| `src/sop/models.py` | Frozen snapshot dataclasses; schema-2 serialisation and parsing | Counts and sales are never negative, a day appears once per series, and `commerce.orders` and `commerce.sales` equal the last day of `commerce.series`. |
| `src/sop/client.py` | Thin WordPress.com calls and retry classification | 401, 403, a revoked token's 400 (`invalid_token`), and WooCommerce's answers for a site without store data fail at once. Timeouts, connection errors, and other 5xx are tried three times. |
| `src/sop/service.py` | API-to-model parsing, source selection, cache policy | API quirks stop here. An authentication error, or an answer that holds until a setting changes, never hides behind cached data. |
| `src/sop/cache.py` | `~/.cache/sop/snapshot-<source>.json` | One file per site or source URL, the store screen's apart from the traffic screen's, so no setup answers with another's numbers. It holds the snapshot, not a rendered frame. |
| `src/sop/auth.py` | WordPress.com OAuth and `~/.config/sop/token-<site>.json` | One token file per site. The store screen's login asks for full access to the site, the traffic screen's for its stats alone. A token is saved only if it can read the configured site, with only allow-listed fields, in a `0600` file; a folder it creates is `0700`, and an existing one keeps its permissions. It logs in with Stats on Paper's Native app, `SHARED_CLIENT_ID`, unless `WPCOM_CLIENT_ID` names another, and sends a secret only when one is set. With no secret and no PKCE the code alone buys a token, so `sop login` listens on both 127.0.0.1 and ::1, and only an answer with its own `state` ends the wait. |
| `src/sop/files.py` | Writing the cache and the token file | A file is replaced whole or not at all: written to a `0600` temp file beside it, fsynced, then atomically renamed over it. |
| `src/sop/config.py` | `.env` and environment parsing | The renderer never imports it. Values are validated once, and errors name the variable to set. App settings the shared app cannot use (`app_refusal`) stop only `sop login`, since a push needs just the saved login. |
| `src/sop/render/layout.py` | The compact and large layouts for every view | `render(snapshot, profile, view=, now=)` is pure. `VIEWS` maps a name to its two bodies. |
| `src/sop/render/chart.py` | Shared chart frame, paired and single-series bars, legend, sparkline | Zero baseline, one pixel minimum for any positive count, sales counted in whole units, series windowed rather than overdrawn. |
| `src/sop/render/palette.py` | Panel sizes, physical palettes, output modes, layout inks | `PanelProfile.kind` is the single source of truth for ink policy and quantisation. A profile proves rendering, not a driver. |
| `src/sop/render/output.py` | RGB canvas to panel palette, and the panel's PNG format | Output never contains a colour the panel cannot show. `render`, `serve`, and `push` write a panel's PNG through one encoder. |
| `src/sop/render/assets.py` | Bundled fonts and provider marks | Loaded once and cached. Font files are the only disk I/O in a render. |
| `src/sop/render/text.py`, `format.py` | Measuring, fitting, and formatting | Geometry and strings only, no drawing decisions. |
| `src/sop/panels/` | Optional device adapters | Importing `sop` never needs GPIO or a vendor library. A failed refresh leaves the previous frame on the panel. |
| `src/sop/http_service.py` | `/v1/stats.json` and `/v1/screen.png` | A non-loopback bind without `SOP_SERVE_TOKEN` is refused by the CLI, and without the token a request must be addressed to `localhost`, `127.0.0.1`, or `[::1]`, which keeps DNS rebinding out. |
| `src/sop/trmnl.py` | Uploading a frame to a TRMNL Webhook Image plugin | Only a profile in `TRMNL_PANELS` is uploaded. The webhook URL is a credential: `https` only, never in a message, a chained exception, or a urllib3 log line. Why a push failed stays in `~/.cache/sop/push-failed-<digest>.json` until one to the same URL works. |
| `src/sop/check.py` | `sop check`: what a TRMNL setup still needs | Each step is done or missing with the next action, a failed last push says why, and no credential is printed, so a person or an AI agent can verify a setup without reading `.env`. |
| `src/sop/schedule.py` | `sop schedule`: `sop push` every 1, 2, 3, 4, 6, or 12 hours, 3 by default | One schedule per computer user: a launchd job on macOS or a crontab line on Linux, other jobs left alone: a crontab line is ours only if it runs `sop push` and carries the marker, lines are split only at newlines as cron splits them, and a crontab that cannot be read is never rewritten. Folders a job cannot run from (macOS's Documents, Desktop, Downloads; a path cron cannot quote or that holds a line break) are refused before anything is written. `--remove` reads no setting, so a broken `.env` cannot keep a schedule running. Tests never call the real `launchctl` or `crontab`. |
| `src/sop/cli.py` | `login`, `check`, `fetch`, `push`, `schedule`, `render`, `display`, `serve` | Each command is useful alone. Only `display` needs hardware. |
| `AGENTS.md` | The runbook an AI agent follows to set up a TRMNL with someone | The person does every account step; secrets go into `.env` by their hand, and progress is read from `sop check`. |
| `trmnl/` | The TRMNL guide for `sop push`, and in `polling/` a TRMNL plugin that polls WordPress.com itself | The plugin is the only Liquid design. Its token is TRMNL's, from its WordPress.com connection with the `stats` scope; no template, file, or form field holds one. `tests/test_trmnl_polling.py` renders its four layouts with a strict Liquid engine and holds them to TRMNL's recipe lint rules. |
| `tests/fixtures/render-hashes.json` | One hash per view and profile | The guard for refactors. Re-record only for an intended visual change, in the same commit as that change. |

## The snapshot

Schema 2 carries the site's `date` that `today` covers and the `utc_offset`
WordPress.com counts its days in, beside the counts, the daily series, and
optional `commerce`. `to_public_json()` adds `age_seconds` and keeps `schema`
as the first key. `snapshot_from_public_json()` reads a cache or another
`sop serve` back and holds it to the rules the fetch keeps: `fetched_at`
falls on `date` on the site's clock, no series day comes after it, and the
sales chart ends on it. A snapshot that breaks one would print one day's
numbers under another's date, so it is refused.

`fetched_at` is when the fetch started, written on the site's clock. The
footer and the two-hour "Refresh delayed" warning are computed from it, so a
stale snapshot served after a failure keeps its original value.

The parser is strict where a wrong value would draw a lie (negative counts,
repeated dates, an unknown schema, today's store figures disagreeing with the
series, a currency that is not a three-letter code) and tolerant elsewhere
(extra keys, any `source` string, which renders with neutral branding).

## WordPress.com

| Purpose | Request |
| --- | --- |
| Today and yesterday | `GET /rest/v1.1/sites/{site}/stats/summary?period=day&num=1&date=YYYY-MM-DD`, once per day |
| Daily trend | `GET /rest/v1/sites/{site}/stats/visits?unit=day&quantity=N&date=YYYY-MM-DD&stat_fields=views,visitors` |
| Orders (store screen) | `GET /wpcom/v2/sites/{site}/stats/orders?unit=day&quantity=N&date=YYYY-MM-DD&stat_fields=orders,total_sales,currency` |

Things learned against the live API that the code depends on:

- The visits endpoint must stay on API v1: version 1.1 rejects tokens that
  carry only the `stats` scope.
- "Today" is the day WordPress.com names. The first summary is asked for
  with no `date`, and the reply names the site's today in `date`, with
  `utc_offset` beside it. Every later call is pinned to that day, and the
  visits series includes its end `date` (read in
  `wp-content/mu-plugins/stats.php`, though the docs say "earlier than"). A
  reply without those fields, or one that names another day, fails the
  fetch, so the cached frame is shown instead.
- `GET /sites/{site}` needs the `sites` scope, which a `stats` token lacks,
  so site identity comes from the token response (`blog_id`, `blog_url`),
  falling back to the configured domain for mapped domains.
- The authorisation screen can grant a different blog than the one
  requested. `sop login` checks the granted blog by name, then by probing the
  stats summary, and refuses to save a token that cannot read the configured
  site. It records `verified_site` so later runs stay offline.
- The orders route is a wpcom/v2 route that declares no scope, and
  WordPress.com then requires `global`, so it refuses a `stats` token with a
  403 (read in `rest-api-plugins/centralized/auth.php`). A token with no
  scope, which WordPress.com grants with full access to the one site picked,
  passes. So the store screen's login asks for no scope, and the traffic
  screen's keeps the least-privilege `stats`.
- On the store screen, any orders failure fails the whole fetch, so a fresh
  snapshot never silently lacks its orders. A 403 there, a 400
  `woocommerce_unauthorized_access`, or a 503 `woocommerce_stats_error` is an
  answer, not an outage: the login may not read the orders, or the site has
  no store data. These hold until the login or `SOP_VIEW` changes, so they
  stop the command with an error naming what to change, without the cache.
  Error codes are read from `error` in the v1 APIs and `code` in wpcom/v2;
  nothing else in an error body is passed on.
- The orders endpoint has not been captured live; its shape comes from the
  server's source. `sop` asks for `total_sales`, what the day's orders came
  to, because `gross_sales` subtracts refunds on the day they are paid and
  can take a day below zero.

## Refresh and caching

`SnapshotService.get_snapshot(max_age)` returns the cached snapshot if it is
younger than `max_age` and its `date` is still the site's day, otherwise it
fetches. `fetch`, `push`, and `display` ask for zero age: run hourly, the
last two would otherwise find the previous run's snapshot fresh to within a
second about every other time. `render` and the HTTP routes use
`SOP_POLL_INTERVAL_SECONDS`.

When a fetch fails and a cached snapshot exists, it is returned with its
timestamp untouched, so the panel shows an honest age, and the reason is
logged. A 401, a 403, or a revoked token's 400 always surfaces instead,
because someone has to know the token is dead. A cache file the current build
cannot parse is treated as absent. A snapshot that cannot be written fails the
command.

Nothing in the code runs on a timer. `sop schedule` asks launchd or cron to
run `sop push`; for `display`, a cron job or systemd timer supplies the
cadence.

## Serving

`sop serve` exposes the JSON and a PNG for any profile and view; the store
view needs `SOP_VIEW=commerce` on the server, which fetches the orders. With
`SOP_SERVE_TOKEN` set, both routes require an exact `Authorization: Bearer`
header, compared in constant time. Responses are `private`, with a `max-age`
of what is left of the snapshot's freshness, and an ETag.

When WordPress.com rejects the server's own login, both routes answer 502
with `{"error": "wordpress_login_rejected"}`, and a `sop` reading from it
raises an authentication error too, so a dead login never hides behind the
reader's cache. When the fetch stops on a setting instead, they answer 502
with `{"error": "setup_error"}`, the server's log names the setting, and a
reader stops too. A refused `SOP_SERVE_TOKEN` is a setting, not a login.

`SOP_SOURCE=url` reuses `SOP_SERVE_TOKEN` as the outbound credential, so a
reader with a token refuses an `http://` `SOP_SOURCE_URL` unless its host is
on this network: an address that is not global, `localhost`, or a `.local`
name. A name with no dot is refused, since the system may add its search
domain and reach a public address.

## Pushing to TRMNL

TRMNL passes a Webhook Image upload to the device untouched, so `sop push`
needs one of the profiles drawn for a TRMNL screen, and checks that, the
webhook URL, and the view before reading a token or making a request. The
four-colour OG's firmware maps each pixel's RGB value to an ink by its own
rule; `tests/test_trmnl_push.py` runs that rule over the profile's colours.

An upload counts as delivered only on a 2xx whose body reports no error.
Redirects are not followed, because `requests` would turn the POST into a GET
of some page and report success, or carry the picture to another host.
TRMNL's own error text is never repeated, because it may quote the URL. A
scheduled push first waits up to two minutes for TRMNL to be reachable,
because a Mac runs the push it slept through before Wi-Fi is back.

When pushes stop, TRMNL keeps showing the last picture, so the footer names
the fetch time and date even when it says "Refresh delayed": a relative
"3 hr old" would still say so days later.

## Rendering

Panels 160 pixels tall or less get the compact layout: one hero number, a
sparkline, one secondary number. Larger panels get three headline numbers
over a bar chart, the same figures on the 1872×1404 panels as on the
800×480 ones, so a larger panel never adds a second views figure beside
today's. The rows above a large chart are spaced in the units of their type,
so a panel taller for its width gives the extra height to the chart.

The store view leads, as WooCommerce's own apps do, with today's sales,
orders, and conversion. Conversion is orders over visitors, stopped at 100%,
since a renewal or an order taken by hand can outnumber the visitors
counted. A currency other than USD, EUR, GBP, or JPY is written by its code,
so a dollar sign never stands for dollars the reader did not mean.

No frame says TODAY or YESTERDAY: e-ink keeps the last frame when the
schedule stops. The footer tells the fetch time on the site's clock, so its
date is the day the figures cover. Every chart names what its bars count,
in its caption or its legend, and that is the only key.

Charts tell the truth about counts. The axis starts at zero, because a
floating baseline turns an ordinary week into a collapse and a recovery. A
positive count always draws at least one pixel. A series longer than the
plot is windowed to the most recent days that fit, and the caption names
that window. Views are solid bars and visitors striped, so a one-bit panel
can tell them apart.

Colour is never the only cue. Four-colour panels reserve red for the
delayed-refresh warning, and an unknown provider gets neutral ink rather
than Jetpack's green. Grey panels draw ink in true black, which a
sixteen-grey palette would otherwise put one step above.

On the sparse palettes, anti-aliasing is a correctness problem: a grey pixel
sits nearer red than black, and on one bit a blended edge cut at half ink
takes whole strokes with it. Text there is drawn aliased and the logo's edge
alpha is snapped, so quantisation is a single nearest-colour pass. Text is
laid out with Pillow's basic engine rather than libraqm, which not every
Pillow wheel bundles, so a frame is byte-identical on every platform.
`output.pixel_values` bridges Pillow 11's `getdata()` and Pillow 12.1's
`get_flattened_data()`; keep both paths.

The Inky driver maps each pixel to the nearest of the panel's own inks
rather than reading palette indices, so the order of a profile's `colors`
does not matter there. No panel has been driven directly from this
repository yet, so treat `sop display` as experimental.

## Guardrails

- Never invent an endpoint field or coerce an unknown response into zero.
  Failing loudly beats publishing a plausible lie.
- Never rewrite `fetched_at` when serving cached data after a failure.
- Never work out the site's day on this side, and never draw it as TODAY:
  WordPress.com names it, and `utc_offset` puts the footer on its clock.
- Never hide a 401, a 403, or a revoked token's 400 behind the cache.
- Never let the renderer read configuration, the network, or hardware.
- Never make importing `sop` require GPIO or a vendor driver.
- Never clear an e-ink panel as part of error handling.
- Never claim a render profile as hardware support.
- Never log or commit tokens, client secrets, raw API responses, or real
  site data in fixtures.
- Never let `sop login` wait on one of localhost's addresses alone, or end
  its wait for an answer without its own `state`: with the shared app, the
  code in that answer is all it takes to get a token.
- Keep `schema` the first key and the payload at the root level.
- Keep the fonts, raster logos, and `py.typed` in the wheel.

## Decisions not to reopen

- The repository is public, the default branch is `main`.
- Base runtime dependencies are Flask, Pillow, python-dotenv, and requests.
  No pandas, Matplotlib, browser renderer, or validation framework.
- On a Raspberry Pi the target is 64-bit Raspberry Pi OS (`aarch64`).
  Everything, extras included, must install from prebuilt `aarch64` wheels,
  except `spidev`, which the `inky` extra builds from source. 32-bit Pi OS
  is not supported: PyPI has no wheels there for Pillow, NumPy, MarkupSafe,
  or gpiod.
- No `omni-epd`: it is git-only, lacks the Waveshare 4.26", and the `Panel`
  protocol already is the abstraction it would provide.
- The default poll interval is an hour. Views are `stats` and `commerce`; the
  variable is `SOP_VIEW`, not "mode", which already means PIL output mode.
- Only some sites are stores, so the screen is the person's choice, asked at
  setup and shown by `sop check`. It is never guessed from the orders
  request: a bad hour there would flip the screen. The screen alone decides
  whether the orders are fetched and the login has full access, so the
  traffic screen's login stays least-privilege.
- `commerce.orders` and `commerce.sales` stay on the wire beside
  `commerce.series`: they are today's store figures, which the renderer reads
  as it reads `today`.
- `sop login` uses Stats on Paper's own WordPress.com app, a Native app
  with no secret, so no one has to create one. An app of the person's own
  stays an option: the polling plugin needs one, and it is safer on a
  computer other people use.
- A TRMNL gets the rendered PNG through the Webhook Image plugin, so it shows
  the same design and branding as every other panel and no one has to expose
  a server.
- The polling plugin in `trmnl/polling/` is the other way onto a TRMNL: TRMNL
  fetches WordPress.com and draws the screen from Liquid, so nothing of the
  person's has to stay on. TRMNL's framework draws it, not `sop`'s renderer,
  so its tests check the numbers and the layout rules, not pixels.
- Parse.ly is recognised in a snapshot and gets its own mark, but there is no
  Parse.ly fetch path. A future adapter needs a capability-aware contract,
  not Jetpack's likes and comments wearing a Parse.ly logo.
