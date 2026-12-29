# Stats on Paper

Put your site's stats from WordPress.com, Jetpack, or Parse.ly on a TRMNL, or
another e-ink display.

![Today's views and visitors over a 30-day chart, as a TRMNL OG with red and yellow inks shows them](assets/previews/trmnl-bwry.png)

After a one-time `sop login`, or with a Parse.ly API secret in place of it,
these commands do the work. Each is useful on its own:

- `sop fetch` prints your stats as JSON;
- `sop render` turns them into a PNG at the panel's exact size;
- `sop push` sends that PNG to your TRMNL, with nothing exposed to the internet;
- `sop schedule` has this computer run `sop push` every few hours;
- `sop display` shows the PNG on a panel wired to this machine;
- `sop serve` publishes the JSON and the PNG over HTTP for another device.

This is an early release: only a TRMNL OG with red and yellow inks has shown
`sop`'s picture so far. The other TRMNL models and the Inky and Waveshare
drivers have not been tried on hardware.

## Set it up with an AI agent

An AI coding agent, such as Claude Code, can set up a TRMNL with you. Give it
this prompt:

> Set up Stats on Paper (https://github.com/Automattic/stats-on-paper) so my
> WordPress.com site's stats show on my TRMNL. Read the repository's AGENTS.md
> first and follow it.

For a site on Parse.ly, say so in the prompt. The agent runs the commands; you
sign in, approve access, add the TRMNL plugin, and paste its webhook URL, and
any Parse.ly API secret, into a file yourself.

## What you need

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
- A WordPress.com account that can see the site's stats. Jetpack-connected
  sites count. Or a Parse.ly plan that includes the Parse.ly API.
- A TRMNL and a Mac or Linux computer that is on most of the day, or one of
  the other panels in the table below.
- On a Raspberry Pi, 64-bit Raspberry Pi OS on a Pi 3 or later, or a Zero 2
  W: `dpkg --print-architecture` prints `arm64`. 32-bit Pi OS is not
  supported.

## Install

```console
git clone https://github.com/Automattic/stats-on-paper.git
cd stats-on-paper
uv sync --locked
[ -f .env ] || install -m 600 .env.example .env
```

`.env` will hold your TRMNL webhook URL, which works like a password, so it
is created readable only by you. The last line keeps one that already exists.
`.env.example` documents every setting.

## Connect your site

For a site on Parse.ly, skip to
["Use Parse.ly instead"](#use-parsely-instead). For any other, stats come from
the WordPress.com REST API. `sop login` signs in with Stats on Paper's own
WordPress.com app, so there is no app to create.

1. In `.env`, fill in `WPCOM_SITE` (your site's domain or numeric ID). For a
   store's screen, also set `SOP_VIEW=commerce`.
2. Authorize once:

   ```console
   uv run sop login
   ```

   Your browser opens on WordPress.com. Choose your site in its site list,
   which may start on another of your sites (⌘F or Ctrl+F finds it in the
   open list), and approve.

   Over SSH, for example on a Raspberry Pi, WordPress.com sends its answer
   to port 7670 on the computer whose browser you use. From that computer,
   open an SSH session that forwards the port, with the `<user>@<pi>` you
   usually connect with, and run `uv run sop login` in it, then open the
   address it prints:

   ```console
   ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:7670:localhost:7670 -L '[::1]:7670:localhost:7670' <user>@<pi>
   ```

   If ssh says it cannot listen on port 7670, another program on your
   computer holds it: close it and try again. If you can't forward a port,
   `uv run sop login --manual` prints a URL to open anywhere and asks for the
   address the browser ends up on, which will not load. That address holds a
   one-time login code, so paste it only into that `sop`. If the page does
   load, another program on that computer received the login: close it and
   log in again.

The command prints `Token saved to` and the token's path,
`~/.config/sop/token-<your site>.json` by default. For the traffic screen,
the default, the login reads that one site's stats. The store screen also
needs the store's orders, which WordPress.com shares only with a login that
has full access to the site, so with `SOP_VIEW=commerce` the login asks for
that. Run `sop login` again after switching to it.

To log in with an app of your own instead, create one at
https://developer.wordpress.com/apps/new with the redirect URL
`http://localhost:7670/callback`, and set `WPCOM_CLIENT_ID` to its Client ID,
plus `WPCOM_CLIENT_SECRET` if its Type is Web.

## Use Parse.ly instead

![Parse.ly's views, engaged minutes, and time per view over a chart of daily views, on a Spectra 6 panel](assets/previews/parsely-impression-7in3.png)

![The same three figures over the day's five most viewed posts](assets/previews/posts-impression-7in3.png)

With `SOP_SOURCE=parsely` there are two screens to choose from. Both show
today's views, engaged minutes, and engaged time per view, as minutes and
seconds. `SOP_VIEW=stats`, the default, draws them over a chart of daily views,
and `SOP_VIEW=posts` over the day's five most viewed posts. `SOP_PERIOD` makes
both cover the last 7 or 30 days instead. On a 250×122 panel,
`stats` has room for the views, their chart, and the engaged minutes, and
`posts` for four posts alone. There is no `sop login`; Parse.ly asks for an API
secret instead.

The [Parse.ly API](https://docs.parse.ly/api/) is an add-on to a Parse.ly
plan, and only admins of the site can see its secret.

1. In the [Parse.ly dashboard](https://dash.parsely.com), open the site and
   go to **API settings** in the account menu. It shows the Site ID, as the
   API key, and the **API secret**. If it shows no API secret, the plan does
   not include the API: ask your Relationship Manager at Parse.ly.
2. In the same menu, open **Preferences** and note the site's time zone.
3. In `.env`, fill in these four lines, adding any it does not have yet, and
   leave the `WPCOM_` ones as they are:

   ```ini
   SOP_SOURCE=parsely
   PARSELY_SITE_ID=example.com
   PARSELY_API_SECRET=
   PARSELY_TIME_ZONE=
   ```

   `PARSELY_SITE_ID` is written exactly as the dashboard shows it, and
   `PARSELY_TIME_ZONE` as a city's, such as `America/New_York`. Treat the API
   secret like a password: anyone who has it can use the Parse.ly API as your
   site.
4. Check it:

   ```console
   uv run sop fetch
   ```

   It prints your numbers as JSON. Compare the views and engaged minutes of
   `yesterday` with the same day in the dashboard, and check that `date` and
   `utc_offset` are the site's own: the numbers look right even with a wrong
   time zone. The first fetch asks Parse.ly for each day of the chart in turn,
   so it takes several seconds longer than later ones, which ask only for the
   last two or three days.

Then carry on as below: `render`, `push`, `schedule`, `display`, and `serve`
work the same.

Parse.ly's API does not say which time zone a site uses. It counts each day
in the site's own, and `PARSELY_TIME_ZONE` tells `sop` which day is today, so
with a wrong one the screen turns to a new day at the wrong hour.

There are no visitors on these screens, because Parse.ly's API counts them
only for each post, author, section, or tag. Added up, someone who read three
posts would count three times. Engaged minutes do add up, so `sop` sums them
over the site's sections.

Small differences from the dashboard are normal: Parse.ly says its API can be
1-2% off it. The views are those of posts, not of the home page, and leave out
Apple News, as the dashboard does by default.

## Show it on a TRMNL

[`trmnl/README.md`](trmnl/README.md) walks through the rest: add TRMNL's
Webhook Image plugin, send the first picture with `uv run sop push`, and have
this computer send a fresh one every few hours with `uv run sop schedule`.
`uv run sop check` lists what is still missing, without printing a secret.

## Render a picture

```console
uv run sop render --panel impression-7in3 -o out.png
```

`out.png` is pixel for pixel what the panel would show.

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

There are three screens. `stats`, the traffic screen and the default, shows
today's views and visitors over a daily chart. `commerce`, the store screen,
shows today's sales in the store's currency and its orders over a daily
sales chart. On panels of 600×400 and up, `stats` adds views per visitor and
`commerce` its conversion, today's orders per visitor. `posts` lists the day's
most viewed posts, and only [Parse.ly](#use-parsely-instead) has it; its
`stats` shows engaged minutes in place of visitors, and it has no store
screen. `--view` picks one for a single command.

![The traffic screen with the last 7 days' figures over the same daily chart, on a Spectra 6 panel](assets/previews/stats-7-days-impression-7in3.png)

On every screen the figures cover today, or a longer period with
`SOP_PERIOD=7-days` or `SOP_PERIOD=30-days`: the last 7 or 30 days added up,
today so far included. The period is named at the top right, the chart stays
daily, and `posts` lists the posts most viewed in those days. Visitors are
counted per day, so someone who came on two days counts twice, as in the 7-
and 30-day highlights of WordPress.com. `--period` picks one for a single
command.

## Show it on a panel

```console
uv sync --extra inky
uv run sop display --panel impression-7in3
```

Run both lines on the machine the panel is wired to. The first installs the
Inky driver for the `impression-*` profiles; on a Raspberry Pi it builds
`spidev`, and a build that stops at a missing `Python.h` needs
`sudo apt install python3-dev`. `waveshare-4in26` needs Waveshare's
`waveshare_epd` package, installed yourself.

That machine needs its own `.env` and login, or it can read from a laptop
running `sop serve --host 0.0.0.0`: set `SOP_SOURCE=url`, `SOP_SOURCE_URL` to
the laptop's address on your network, such as `http://192.168.1.20:5000`, or
an `https://` one, and the same `SOP_SERVE_TOKEN` on both.

Set `SOP_PANEL` to skip the flag, and run it hourly from cron or a systemd
timer.

## Serve it to another device

```console
uv run sop serve
```

This publishes `GET /v1/stats.json` and `GET /v1/screen.png?panel=<profile>`
at `http://127.0.0.1:5000`. `panel` defaults to `trmnl`, and `&view=` picks
the screen, `SOP_VIEW` by default; the store screen needs
`SOP_VIEW=commerce` on the server, and the posts screen a server that reads
Parse.ly. `&period=` picks the days its figures cover, `SOP_PERIOD` by default.
`--host` and `--port` change the address.
`SOP_SERVE_TOKEN` makes both routes require a bearer token; without it, the
server listens only on localhost and answers only requests addressed to it.
It is Flask's development server: put
an HTTPS proxy in front of it before anything on the internet can reach it,
and set `SOP_SERVE_TOKEN` then too, since the proxy reaches it on localhost.

## If something goes wrong

| You see | Try this |
| --- | --- |
| `The granted token ... cannot read stats for ...` | On the authorization screen, pick the site named in `WPCOM_SITE`. |
| `No token found at ...` or `The saved token grants ..., but WPCOM_SITE is ...` | Run `uv run sop login`, or point `SOP_TOKEN_PATH` at the token you meant. |
| `Panel '...' is render-only and has no local driver` | Use `render` for the PNG, or `sop push` to a TRMNL. |
| `This snapshot has no commerce data` | Set `SOP_VIEW=commerce` on the `sop serve` this reads from, which must read WordPress.com. |
| `This snapshot has no top posts` | Set `SOP_VIEW=stats`, or read from a `sop serve` with `SOP_SOURCE=parsely`. |
| `This snapshot has ... of the last ... days` | Set `SOP_SERIES_DAYS` to at least the days of `SOP_PERIOD` on the `sop serve` this reads from, and restart it. |
| `WordPress.com rejected the token` | The login was revoked, or it may no longer read the site's stats. Run `uv run sop login`. |
| `WordPress.com accepted this login for stats but refused it for orders` | With `SOP_VIEW=commerce` in `.env`, run `uv run sop login` again as an administrator or shop manager of the store. If the site has no WooCommerce store, set `SOP_VIEW=stats`. |
| `WordPress.com has no WooCommerce data for this site` | If the site has no WooCommerce store, set `SOP_VIEW=stats`. If it has one, check that Jetpack is connected on it. |
| `This login may not read the store's data` | If the site has no WooCommerce store, set `SOP_VIEW=stats`. If it has one, run `uv run sop login` again as one of its administrators or shop managers, with a WordPress.com account connected to the site through Jetpack. |
| `Parse.ly refused PARSELY_SITE_ID and PARSELY_API_SECRET` | Copy both again from **API settings** in the Parse.ly dashboard. If the secret was rotated there, the old one may have expired. |
| `Parse.ly has no traffic for this site on any of ... days` | Unless the site really had none, write `PARSELY_SITE_ID` exactly as the Parse.ly dashboard shows it, capitals included. |
| A new day starts at the wrong hour with Parse.ly | Set `PARSELY_TIME_ZONE` to the time zone on the dashboard's **Preferences** page. |
| The footer says `Refresh delayed` (on 250×122 panels, the fetch date and time in bold) | The last successful fetch was over two hours ago. Run `uv run sop fetch` to see the error. |

Anything else: [open an issue](https://github.com/Automattic/stats-on-paper/issues).

## More

- [CHANGELOG.md](CHANGELOG.md) for what changed in each release.
- [ARCHITECTURE.md](ARCHITECTURE.md) for how the pieces fit and why.
- [CONTRIBUTING.md](CONTRIBUTING.md) to set up for development.
- [SECURITY.md](SECURITY.md) to report a security problem.

Licensed under GPL-2.0-or-later. The bundled fonts and product marks have their
own notes in [COPYRIGHT.md](COPYRIGHT.md).
