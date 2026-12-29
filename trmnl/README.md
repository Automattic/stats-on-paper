# Stats on a TRMNL

`sop push` draws your stats for your TRMNL model and uploads the picture to
TRMNL's **Webhook Image** plugin, which shows it exactly as drawn. Nothing on
your network has to be reachable from the internet, and the device needs no
code from this repository.

A working setup has three parts: access to your site's stats, the plugin's Webhook
URL, and a schedule that has your computer send a fresh picture every few
hours. TRMNL shows the last picture it was sent, so without the schedule your
screen keeps the first one for good. `uv run sop check` shows which parts are
done, and ends with `All set` once all three are.

A TRMNL OG with red and yellow inks shows the picture as drawn. The
black-and-white OG and the TRMNL X have not been tried yet; tell us how it
goes in an [issue](https://github.com/Automattic/stats-on-paper/issues).

![The stats screen as the four-colour TRMNL OG shows it](../assets/previews/trmnl-bwry.png)

## What you need

1. **Stats on Paper, installed and connected to your stats.** Follow
   "Install" and "Connect your site" in the [main README](../README.md), or
   ["Use Parse.ly instead"](../README.md#use-parsely-instead). You are ready
   when `uv run sop fetch` prints your numbers.
2. **A TRMNL**, any model in the table below.
3. **A Mac or Linux computer that is on most of the day**, such as a
   Raspberry Pi.
4. **On a Mac, the `stats-on-paper` folder outside Documents, Desktop, and
   Downloads**, which macOS does not let scheduled jobs read. If it is there,
   move it to your home folder and run `uv sync --locked` inside it.

| Your TRMNL | `SOP_PANEL` | Picture |
| --- | --- | --- |
| TRMNL OG, black and white | `trmnl` | 800×480, black and white |
| TRMNL OG, black, white, red, and yellow | `trmnl-bwry` | 800×480, four colours |
| TRMNL X | `trmnl-x` | 1872×1404, sixteen greys |

## 1. Add the Webhook Image plugin

In TRMNL, go to **Plugins**, search for **Webhook Image**, and open it. On
the **Add Webhook Image** page, give it a name, such as `Stats on Paper`,
leave the other settings as they are, and choose **Save**. The plugin's
settings now show a **Webhook URL**. Keep it to yourself: anyone who has it
can change what your TRMNL shows.

## 2. Connect `sop` to the plugin

In `.env` in the `stats-on-paper` folder, fill in these two lines:

```ini
SOP_TRMNL_WEBHOOK_URL=https://trmnl.com/api/plugin_settings/.../image
SOP_PANEL=trmnl-bwry
```

`SOP_TRMNL_WEBHOOK_URL` is the whole Webhook URL from step 1. `SOP_PANEL` is
your model, from the table above; TRMNL shows the picture exactly as it is
sent, so it has to match your device. `uv run sop check` ends with
`Ready to push` once everything `sop push` needs is in place. Then send your
stats once:

```console
uv run sop push
```

It prints something like
`Sent the trmnl-bwry screen for example.com to TRMNL: numbers from 2026-11-20 14:59 UTC+1, 3,380 bytes.`

## 3. See it on the screen

TRMNL puts the new plugin on your device's playlist. Your TRMNL shows the
picture the next time it wakes and reaches the plugin, which depends on the
device's refresh rate in TRMNL. Show it as a full-screen item, not inside a
mashup, where TRMNL would shrink it.

## 4. Send a new picture every few hours

From the `stats-on-paper` folder, run:

```console
uv run sop schedule
```

On a Mac this adds a launchd job, and on Linux a line in your crontab.
Either way, your computer sends a new picture every three hours, at 00:17,
03:17, 06:17, and so on. The stats are daily counts, so that keeps today's
numbers recent; `--every` picks another number of hours: 1, 2, 3, 4, 6, or
12. A Mac that was asleep at a push time sends one as soon as it wakes.
Running the command again replaces the schedule. Pushing does not wake your
TRMNL or use its battery; the device's refresh rate in TRMNL decides that.

On a Mac, a notification then says a background item was added. That is this
schedule, listed as `sop` in System Settings → General → Login Items &
Extensions. Leave it switched on.

Every run adds a line to `push.log` in the `stats-on-paper` folder; after the
first scheduled time, its last line should begin with `Sent the`. If a push
fails, your TRMNL keeps the last picture, and `uv run sop check` says why
until a push works. To stop the schedule, run `uv run sop schedule --remove`.

## What the screen shows

Today's views, visitors, and views per visitor over a chart of the last 30
days, on a TRMNL OG and a TRMNL X alike. The footer, such as
`Updated 14:59 UTC+1 · 20 Nov`, says when `sop` fetched those numbers, on
your site's clock, the time zone in its WordPress settings. While your
computer is off or asleep, TRMNL keeps the last picture, and that time tells
you how old it is.

If `sop` cannot fetch new numbers for more than two hours, it sends the
last numbers it has, and the footer says `Refresh delayed · 14:59 UTC+1 · 20 Nov`
instead, in red on the four-colour OG.

With Parse.ly as the source, the figures are today's views, engaged minutes,
and engaged time per view, in minutes and seconds, and the clock is the one
`PARSELY_TIME_ZONE` names. `SOP_VIEW=posts` shows the day's five most viewed
posts in place of the chart.

For figures of more than one day, set `SOP_PERIOD=7-days` or
`SOP_PERIOD=30-days`: every screen then adds up the last 7 or 30 days, today so
far included, and names them at the top right. The chart stays daily.

![Parse.ly's traffic screen as the four-colour TRMNL OG shows it](../assets/previews/parsely-trmnl-bwry.png)

![Parse.ly's top posts as the four-colour TRMNL OG shows them](../assets/previews/posts-trmnl-bwry.png)

A WooCommerce store can show its sales, orders, and conversion instead: set
`SOP_VIEW=commerce` and run `uv run sop login` again, as the
[main README](../README.md#connect-your-site) explains.

## If something goes wrong

`sop push` says what went wrong and what to change. The messages you are
most likely to see:

| Message | What to do |
| --- | --- |
| `TRMNL does not recognise that address`, `TRMNL answered with a redirect`, or `not a usable address` | Copy the Webhook URL again from the Webhook Image plugin's settings. TRMNL can change it, so this can happen to a setup that worked. |
| `push.log` gets no new lines | Run `uv run sop check`. On a Mac, check that `sop` is switched on in System Settings → General → Login Items & Extensions. |
| `TRMNL accepts a push about 12 times an hour` | Something is running `sop push` too often. `uv run sop schedule` pushes every three hours, which is enough. |
| `Could not reach TRMNL` or `TRMNL refused the upload (403)` | Wait for the next run. If it keeps happening, check this computer's internet connection. |
| `WARNING: Could not fetch fresh stats` | `sop` sent the last numbers it had. Run `uv run sop fetch` to see the problem. |

For messages about the login or the store, see the end of the
[main README](../README.md#if-something-goes-wrong). If the screen looks
wrong, for example cut off or in the wrong colours, check that `SOP_PANEL`
matches your TRMNL; `uv run sop render -o out.png` draws the picture
`sop push` sends.

## Without a computer: the polling plugin

[`polling/`](polling/README.md) is a TRMNL plugin that asks WordPress.com for
your stats itself. You connect WordPress.com once in TRMNL, and TRMNL fetches
the numbers and draws the screen, so no computer has to stay on. It is an
experiment beside `sop push`.
