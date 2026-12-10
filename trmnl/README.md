# Stats on a TRMNL

`sop push` draws your stats for your TRMNL model and uploads the picture to
TRMNL's **Webhook Image** plugin. The device shows the same layout, chart, and
Jetpack or Parse.ly branding as every other panel this project supports.
Nothing on your network has to be reachable from the internet, and the device
needs no code from this repository.

A working setup has three parts:

1. **A login for your site**, so `sop` can read its stats.
2. **The Webhook Image plugin's URL**, so `sop` can send the picture.
3. **A schedule**, so your computer sends a fresh picture every few hours.
   TRMNL shows the last picture it was sent, so without the schedule your
   screen keeps the first one for good.

`uv run sop check` shows which parts are done, and ends with `All set` once
all three are.

> **Status:** a TRMNL OG with red and yellow inks shows the picture as drawn.
> The black-and-white OG and the TRMNL X have not been tried yet. Tell us how
> it goes in an [issue](https://github.com/Automattic/stats-on-paper/issues).

![The stats screen as the four-colour TRMNL OG shows it](../assets/previews/trmnl-bwry.png)

## What you need

1. **Stats on Paper, installed and logged in.** Follow "Install" and "Connect
   your site" in the [main README](../README.md). You are ready when
   `uv run sop fetch` prints your numbers.
2. **A TRMNL**, any model in the table below.
3. **A Mac or Linux computer that is on most of the day.** It sends the
   picture every few hours. A Mac that slept through a push sends one as soon
   as it wakes. A Raspberry Pi running 64-bit Raspberry Pi OS works too.
4. **On a Mac, the `stats-on-paper` folder outside Documents, Desktop, and
   Downloads.** macOS does not let scheduled jobs read those folders, so step
   4 refuses to set the schedule up there. If you cloned it there, move the
   folder to your home folder, then run `uv sync --locked` inside it.

| Your TRMNL | `SOP_PANEL` | Picture |
| --- | --- | --- |
| TRMNL OG, black and white | `trmnl` | 800×480, black and white |
| TRMNL OG, black, white, red, and yellow | `trmnl-bwry` | 800×480, four colours |
| TRMNL X | `trmnl-x` | 1872×1404, sixteen greys |

## 1. Add the Webhook Image plugin

In TRMNL, go to **Plugins**, search for **Webhook Image**, and open it. On
the **Add Webhook Image** page, give it a name, such as `Stats on Paper`, and
choose **Save**. Leave the other settings as they are.

The plugin's settings now show a **Webhook URL**. Keep it to yourself: anyone
who has it can change what your TRMNL shows.

## 2. Connect `sop` to the plugin

Open `.env` in the `stats-on-paper` folder. Find these two lines and fill
them in. If one is not there, add it at the end of the file.

```ini
SOP_TRMNL_WEBHOOK_URL=https://trmnl.com/api/plugin_settings/.../image
SOP_PANEL=trmnl-bwry
```

- `SOP_TRMNL_WEBHOOK_URL` is the whole Webhook URL from step 1.
- `SOP_PANEL` is your model, from the table above. TRMNL shows the picture
  exactly as it is sent, so it has to match your device.

To see what is still missing, run `uv run sop check`. It ends with
`Ready to push` once everything `sop push` needs is in place, and it never
prints your secrets. Then send your stats once:

```console
uv run sop push
```

It prints something like
`Sent the trmnl-bwry screen for example.com to TRMNL: numbers from 2026-11-20 14:59 UTC+1, 3,380 bytes.`

## 3. See it on the screen

TRMNL puts a new plugin on your device's playlist. Your TRMNL shows the
picture the next time it wakes and reaches this plugin, which depends on the
refresh rate set for the device in TRMNL. Show it as a full-screen item, not
inside a mashup, where TRMNL would have to shrink it.

## 4. Send a new picture every few hours

TRMNL keeps showing the picture from step 2 until it gets another one, while
today's views and visitors keep growing. So the last step has your computer
push on a schedule. From the `stats-on-paper` folder, run:

```console
uv run sop schedule
```

On a Mac this adds a launchd job, and on Linux a line in your crontab. Either
way, your computer sends a new picture every three hours, at 00:17, 03:17,
06:17, and so on, on its own clock. The stats are daily
counts, so that keeps today's numbers recent. For another interval, add
`--every` and a number of hours: 1, 2, 3, 4, 6, or 12. For example,
`uv run sop schedule --every 6` pushes at 00:17, 06:17, 12:17, and 18:17.

A Mac that was asleep at a push time sends one as soon as it wakes, after
waiting up to two minutes for its network. Running the command again replaces
the schedule rather than adding a second one. `uv run sop check` now ends
with `All set`.

How often your TRMNL wakes, and so its battery life, is set separately: the
device's refresh rate in TRMNL. Pushing more often does not wake it.

On a Mac, a notification then says a background item was added. That is this
schedule: System Settings → General → Login Items & Extensions lists it as
`sop`. Leave it switched on.

Check the first scheduled run: after the first time `sop schedule` names,
open `push.log` in the `stats-on-paper` folder. Its last line should begin
with `Sent the` and give that time. Every run adds a line, so the file also
shows when anything went wrong.

To stop the schedule:

```console
uv run sop schedule --remove
```

## What the screen shows

Today's views, visitors, and views per visitor over a chart of the last 30
days. The TRMNL X adds a row with yesterday's views, today's likes and
comments, and either today's orders (with `SOP_COMMERCE=true`) or the busiest
day in the chart. The footer says `Updated 14:59 UTC+1 · 20 Nov`, when `sop`
fetched those numbers, on your site's clock: the time zone set in its
WordPress settings, which also decides when its day starts.

If your computer is off or asleep, TRMNL keeps showing the last picture, and
that time tells you how old it is.

If `sop` cannot reach WordPress.com for more than two hours, it sends the last
numbers it has and the footer says `Refresh delayed · 14:59 UTC+1 · 20 Nov`
instead, still with the time those numbers were fetched. On the four-colour OG
that warning is red. `push.log` says why: each run that used older numbers
adds a line starting `WARNING: Could not fetch fresh stats`.

If your site sells through WooCommerce, it can show your store instead:
set `SOP_COMMERCE=true`, `SOP_VIEW=commerce`, and `WPCOM_SCOPE=site`, then
run `uv run sop login` again. WordPress.com shares a store's orders only
with a login that has full access to the site. The store screen shows
today's sales, orders, and conversion (today's orders per visitor), over a
chart of daily sales. Every other site keeps the traffic screen, the
default. `uv run sop check` says which screen a push draws.

## If something goes wrong

`sop push` says what went wrong and what to change. The messages you are
most likely to see:

| Message | What to do |
| --- | --- |
| `Missing SOP_TRMNL_WEBHOOK_URL` or `Missing SOP_PANEL` | Do step 2. |
| `SOP_TRMNL_WEBHOOK_URL must start with https://` | Copy the whole Webhook URL again, including `https://`. |
| `TRMNL does not recognise that address`, `TRMNL answered with a redirect`, or `not a usable address` | Copy the Webhook URL again from the Webhook Image plugin's settings. |
| `SOP_PANEL is ..., which is not a TRMNL model` | Set `SOP_PANEL` to `trmnl`, `trmnl-bwry`, or `trmnl-x`. |
| `push.log` gets no new lines | Run `uv run sop check`. On a Mac, check that `sop` is switched on in System Settings → General → Login Items & Extensions. |
| `TRMNL accepts a push about 12 times an hour` | Something is running `sop push` too often. `uv run sop schedule` pushes every three hours, which is enough. |
| `Could not reach TRMNL` or `TRMNL refused the upload (403)` | Wait for the next run. If it keeps happening, check this computer's internet connection. |
| `WARNING: Could not fetch fresh stats` | `sop` sent the last numbers it had. Run `uv run sop fetch` to see the problem with WordPress.com. |
| `No token found at ...` | Run `uv run sop login` from the main README. |
| `WordPress.com accepted this login for stats but refused it for orders` | Set `WPCOM_SCOPE=site` and run `uv run sop login` again. If it is already `site`, log in again as an administrator or shop manager of the store. If your site has no WooCommerce store, set `SOP_COMMERCE=false` and `SOP_VIEW=stats`. |
| `WordPress.com has no WooCommerce data for this site` | If your site has no WooCommerce store, set `SOP_COMMERCE=false` and `SOP_VIEW=stats`. If it has one, check that Jetpack is connected on it. |
| `This login may not read the store's data` | If your site has no WooCommerce store, set `SOP_COMMERCE=false` and `SOP_VIEW=stats`. If it has one, run `uv run sop login` again as one of its administrators or shop managers, with a WordPress.com account connected to the site through Jetpack. |

If the screen looks wrong, for example cut off or in the wrong colours, check
that `SOP_PANEL` matches your TRMNL. To look at the picture `sop push`
sends, run `uv run sop render -o out.png` and open `out.png`. It may reuse
numbers fetched in the last few minutes, while `sop push` always fetches, so
the figures and the time can be newer on the TRMNL.

## Without a computer: the polling plugin

[`polling/`](polling/README.md) is a TRMNL plugin that asks WordPress.com for
your stats itself. You connect WordPress.com once in TRMNL, and TRMNL fetches
the numbers and draws the screen, so no computer has to stay on. It is an
experiment beside `sop push`; its README says how to set it up.

## Polling with Liquid templates

The `.liquid` files here are a separate, simpler design that TRMNL draws on
its own servers from `sop serve`'s JSON. They are for people who already run
`sop serve` behind HTTPS on a public address. Create a private plugin (this
needs the Developer edition) with the Polling strategy, set the polling URL to
`https://your-host/v1/stats.json`, and add the header
`Authorization=Bearer YOUR_SOP_SERVE_TOKEN` (capital B). Paste each file into
the markup box with the same name: `shared.liquid` into Shared, `full.liquid`
into Full, and so on.

TRMNL wraps each layout in its own `view` element and applies the screen's
size, bit depth, and colour classes itself, so the markup uses only framework
classes. The chart fills whatever height the numbers leave (`stretch-y` in a
`layout--col`), and the delayed warning is `text--red` with `1bit:`, `2bit:`,
and `4bit:` overrides to black.

`tests/test_trmnl_templates.py` renders every layout against the real payload
with a strict Liquid engine, and checks two rules from TRMNL's recipe linter:
no `view--*` wrapper in the markup, and no more than six inline style
declarations in all. The only TRMNL-supplied filter the templates use is
`number_with_delimiter`; the test registers exactly that one, so reaching for
a second fails the test until it is registered there and named here.
