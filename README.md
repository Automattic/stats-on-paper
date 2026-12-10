# Stats on Paper

Put your WordPress.com or Jetpack site's stats on a TRMNL, or another e-ink
display.

![Today's views and visitors over a 30-day chart, as a TRMNL OG with red and yellow inks shows them](assets/previews/trmnl-bwry.png)

On a TRMNL, a setup has three parts: a login for your site, TRMNL's Webhook
Image plugin, and a schedule that has your Mac or Linux computer send a
fresh picture every few hours. TRMNL shows the last picture it was sent, so
the schedule is what keeps the numbers current.

After a one-time `sop login`, these commands do the work. Each is useful on
its own, so you can stop wherever you like:

- `sop fetch` prints your stats as JSON;
- `sop render` turns that JSON into a PNG at the panel's exact size;
- `sop push` sends that PNG to your TRMNL, with nothing exposed to the internet;
- `sop schedule` has this computer run `sop push` every few hours;
- `sop display` pushes the PNG to a panel plugged into this machine;
- `sop serve` publishes the JSON and the PNG over HTTP for another device to
  poll.

Only `display` needs a panel wired to this machine. Everything else runs on a
laptop.

> **Status:** early release. Fetching, rendering, and serving are tested. A
> TRMNL OG with red and yellow inks shows `sop push`'s picture as drawn; the
> other TRMNL models have not been tried yet. The Inky and Waveshare drivers
> exist but have not yet been run against a physical panel from this
> repository.

## Set it up with an AI agent

An AI coding agent, such as Claude Code, can do the setup for a TRMNL with
you. Give it this prompt:

> Set up Stats on Paper (https://github.com/Automattic/stats-on-paper) so my
> WordPress.com site's stats show on my TRMNL. Read the repository's AGENTS.md
> first and follow it.

The agent runs the commands. You sign in, approve access, add the TRMNL
plugin, and paste two secrets into a file, in your own browser and editor.
With your OK, the agent then sets up the schedule. `uv run sop check`
shows both of you what is left, and ends with `All set` when it is done.

## What you need

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
- A WordPress.com account that can see the site's stats. Jetpack-connected
  sites count.
- A TRMNL, and a Mac or Linux computer that is on most of the day to send
  it a fresh picture every few hours. Or one of the other panels in the
  table below.
- On a Raspberry Pi, 64-bit Raspberry Pi OS on a Pi 3 or later, or a
  Zero 2 W: `dpkg --print-architecture` prints `arm64`. `sop` is not
  supported on 32-bit Pi OS, where Pillow and NumPy have no prebuilt
  packages.

## Install

```console
git clone https://github.com/Automattic/stats-on-paper.git
cd stats-on-paper
uv sync --locked
[ -f .env ] || install -m 600 .env.example .env
```

`.env` will hold your app's secret and your TRMNL webhook URL, so it is
created readable only by you, and the last line keeps one that already
exists. An install that copied it with `cp` can run `chmod 600 .env`.

## Connect your site

Stats come from the WordPress.com REST API, which needs a free OAuth app.

1. Open the [WordPress.com Applications Manager](https://developer.wordpress.com/apps/)
   and create an application. Name and description are up to you. Set the
   redirect URL to exactly `http://localhost:7670/callback`.
2. In `.env`, fill in `WPCOM_CLIENT_ID`, `WPCOM_CLIENT_SECRET`, and
   `WPCOM_SITE` (your site's domain or numeric ID).
3. Authorize once:

   ```console
   uv run sop login
   ```

   Your browser opens on WordPress.com. Choose your site in its site list,
   which may start on another of your sites; with many sites, open the list
   and press ⌘F (Ctrl+F) to find it. Approve access, and `sop` picks up the
   answer by itself; the browser tab then says you can close it. If the
   browser cannot reach this computer, for example because `sop` runs on a
   Raspberry Pi you reach over SSH, run `uv run sop login --manual` instead.
   It prints a URL to open anywhere, then asks you to paste the address the
   browser ends up on, which will not load.

When it works, the command prints `Token saved to` and the file's path (by
default `~/.config/sop/token-<your site>.json`, so each site keeps its own).
The token is stored with private file permissions and grants stats access to
that one site only.

The store screen needs more: WordPress.com shares a store's orders only with
a login that has full access to the site. Set `WPCOM_SCOPE=site` before
logging in to ask for that, for the one site.

For one login that covers several sites, set `WPCOM_SCOPE=global` before
logging in. You can then change `WPCOM_SITE` without logging in again.

An app registered with an older version of this guide uses
`http://localhost/callback`. Add `http://localhost:7670/callback` to its
redirect URLs, or keep the old one and use `sop login --manual`.

## Show it on a TRMNL

After logging in, two more steps finish the setup.
[`trmnl/README.md`](trmnl/README.md) walks through both.

1. **Connect the plugin.** In TRMNL, add the Webhook Image plugin. Put its
   Webhook URL in `.env` as `SOP_TRMNL_WEBHOOK_URL`, and your model as
   `SOP_PANEL` (`trmnl`, `trmnl-bwry`, or `trmnl-x`). Then send the first
   picture:

   ```console
   uv run sop push
   ```

   This draws the screen for your model and uploads it to the plugin, which
   shows it exactly as drawn. Nothing has to be reachable from the internet.

2. **Schedule it.** Have this computer send a new picture every three
   hours, at 00:17, 03:17, 06:17, and so on:

   ```console
   uv run sop schedule
   ```

   `--every` picks another interval, in hours: 1, 2, 3, 4, 6, or 12. The
   stats are daily counts, so every three hours keeps today's numbers recent.
   On a Mac this adds a launchd job, which also sends a picture as soon as
   the Mac wakes if it slept through a push. On Linux it adds a line to your
   crontab. Each run adds a line to `push.log`, and
   `uv run sop schedule --remove` stops it.

`uv run sop check` lists what is still missing, without printing a secret,
and ends with `All set` once all three parts are in place.

## Render a picture

```console
uv run sop fetch
uv run sop render --panel impression-7in3 -o out.png
```

Open `out.png`. That is pixel for pixel what the panel would show. The first
command is optional; `render` fetches on its own.

| Profile | Size | Colors | Driver |
| --- | --- | --- | --- |
| `waveshare-2in13` | 250×122 | black/white | render only |
| `waveshare-2in13-four-color` | 250×122 | black/white/red/yellow | render only |
| `impression-4in0` | 600×400 | Spectra 6 | Inky, untested on hardware |
| `waveshare-4in26` | 800×480 | black/white | Waveshare, driver not on PyPI |
| `waveshare-4in26-four-color` | 800×480 | black/white/red/yellow | render only |
| `impression-7in3` | 800×480 | Spectra 6 | Inky, untested on hardware |
| `waveshare-10in3` | 1872×1404 | 4-level grayscale | render only |
| `trmnl` | 800×480 | black/white | TRMNL OG via `sop push`, untested on a device |
| `trmnl-bwry` | 800×480 | black/white/red/yellow | TRMNL OG (B/W/R/Y) via `sop push`, shown on a device |
| `trmnl-x` | 1872×1404 | 16-level grayscale | TRMNL X via `sop push`, untested on a device |

"Render only" means you get a correct image for that panel, but this
repository does not ship a driver for it.

![Compact 250×122 layout](assets/previews/waveshare-2in13.png)

There are two screens. `stats` (the default) shows today's views and visitors
over a daily chart. `commerce` shows today's sales, in the store's currency,
and orders over a daily sales chart. On panels of 600×400 and up, `stats`
also shows views per visitor and `commerce` its conversion, today's orders
per visitor. `commerce` needs a WooCommerce store, `SOP_COMMERCE=true`, and a
login made with `WPCOM_SCOPE=site`.

```console
uv run sop render --view commerce --panel impression-7in3 -o store.png
```

## Show it on a panel

```console
uv sync --extra inky
uv run sop display --panel impression-7in3
```

The first line installs the Inky driver, which covers the two `impression-*`
profiles. Run both lines on the machine the panel is wired to. `display`
works with `waveshare-4in26` only if you have installed Waveshare's
`waveshare_epd` package yourself. Otherwise stick with `render` for that panel.

On a Raspberry Pi, the Inky driver's `spidev` has no prebuilt package, so
`uv sync` builds it with the compiler Raspberry Pi OS includes. If that
build stops at a missing `Python.h`, run `sudo apt install python3-dev` and
sync again.

That machine needs its own `.env` and token, so repeat the login there. Or
point it at a laptop running `sop serve --host 0.0.0.0`: set `SOP_SOURCE=url`,
`SOP_SOURCE_URL`, and the same `SOP_SERVE_TOKEN` in the panel machine's `.env`.
`SOP_SOURCE_URL` is the laptop's address on your network, such as
`http://192.168.1.20:5000`, or an `https://` one: `sop` will not send the
token over plain HTTP to anywhere else.

Set `SOP_PANEL` in `.env` to skip the flag. Run it from cron or a systemd
timer. The stats are daily totals, so once an hour is plenty.

## Serve it to another device

```console
uv run sop serve
```

This publishes `GET /v1/stats.json` and `GET /v1/screen.png?panel=<profile>`
at `http://127.0.0.1:5000`. Leave `panel` off to get `trmnl`, and add
`&view=commerce` for the store screen. `--host` and `--port` change the
address. Set `SOP_SERVE_TOKEN` to require a bearer token. Without one the
server refuses to listen on anything but localhost. It is Flask's development
server, so put an HTTPS proxy in front of it before pointing anything on the
internet at it, and set `SOP_SERVE_TOKEN` then too: a proxy on the same
machine reaches the server on localhost, where no token is otherwise needed.

## Settings

Everything is read from `.env`, and `.env.example` documents every variable.
The ones you are most likely to touch:

| Variable | What it does | Default |
| --- | --- | --- |
| `SOP_TRMNL_WEBHOOK_URL` | The Webhook Image plugin `sop push` uploads to | none |
| `SOP_PANEL` | Which panel `render`, `display`, and `push` target | none |
| `SOP_VIEW` | `stats` or `commerce` | `stats` |
| `SOP_SERIES_DAYS` | How many daily points to fetch | `30` |
| `SOP_POLL_INTERVAL_SECONDS` | How long a fetched snapshot is reused | `3600` |
| `SOP_COMMERCE` | Also fetch WooCommerce orders and sales; needs `WPCOM_SCOPE=site` | `false` |
| `SOP_TOKEN_PATH` | Where the login token lives | `~/.config/sop/token-<site>.json`, or `token.json` with `WPCOM_SCOPE=global` |

## If something goes wrong

| You see | Try this |
| --- | --- |
| `The granted token ... cannot read stats for ...` | On the authorization screen, pick the site named in `WPCOM_SITE`, or log in with `WPCOM_SCOPE=global`. |
| `No token found at ...` | Run `uv run sop login`, or point `SOP_TOKEN_PATH` at the token you meant. |
| `Panel '...' is render-only and has no local driver` | Use `render` for the PNG, or `sop push` to a TRMNL. |
| `This snapshot has no commerce data` | Set `SOP_COMMERCE=true` where `fetch` runs, then run `uv run sop fetch` once to replace the cached snapshot. |
| `WordPress.com accepted this login for stats but refused it for orders` | Set `WPCOM_SCOPE=site` and run `uv run sop login` again. If it is already `site`, log in again as an administrator or shop manager of the store. If the site has no WooCommerce store, set `SOP_COMMERCE=false` and `SOP_VIEW=stats`. |
| `WordPress.com has no WooCommerce data for this site` | If the site has no WooCommerce store, set `SOP_COMMERCE=false` and `SOP_VIEW=stats`. If it has one, check that Jetpack is connected on it. |
| `This login may not read the store's data` | If the site has no WooCommerce store, set `SOP_COMMERCE=false` and `SOP_VIEW=stats`. If it has one, run `uv run sop login` again as one of its administrators or shop managers, with a WordPress.com account connected to the site through Jetpack. |
| The footer says `Refresh delayed` (on 250×122 panels, the fetch date and time in bold) | The last successful fetch was over two hours ago. Run `uv run sop fetch` to see the error, or delete your site's `snapshot-*.json` in `~/.cache/sop/` first. |

Anything else: [open an issue](https://github.com/Automattic/stats-on-paper/issues).

## More

- [CHANGELOG.md](CHANGELOG.md) for what changed in each release.
- [ARCHITECTURE.md](ARCHITECTURE.md) for how the pieces fit and why.
- [CONTRIBUTING.md](CONTRIBUTING.md) to set up for development.
- [SECURITY.md](SECURITY.md) to report a security problem.

Licensed under GPL-2.0-or-later. The bundled fonts and product marks have their
own notes in [COPYRIGHT.md](COPYRIGHT.md).
