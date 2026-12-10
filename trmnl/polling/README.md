# Stats on a TRMNL, fetched by TRMNL

> **Status:** an experiment. `sop push` in the [TRMNL guide](../README.md) is
> the supported way to put your stats on a TRMNL.

This folder is a TRMNL private plugin that asks WordPress.com for your stats
itself. You connect WordPress.com once in TRMNL; TRMNL then fetches your stats
every two hours on its own servers and draws the screen from `full.liquid`,
so no computer of yours has to stay on and there is no token to copy. The
cost is that TRMNL keeps the WordPress.com sign-in, and TRMNL's framework
draws the screen instead of `sop`'s renderer.

## What you need

- **TRMNL's Developer edition**, which private plugins need.
- **A WordPress.com app.** The one `sop login` uses works: its page under
  https://developer.wordpress.com/apps shows its Client ID and Client Secret.
  To make one, follow step 3 of [`AGENTS.md`](../../AGENTS.md).

## Set it up

1. In your WordPress.com app's settings, add this to **Redirect URLs**,
   keeping the ones already there:

   ```text
   https://trmnl.com/plugin_settings/private_plugin/oauth/redirect
   ```

   TRMNL uses this one address for every private plugin.
2. Make the file TRMNL imports. From the `stats-on-paper` folder:

   ```console
   zip -j ~/stats-on-paper-polling.zip trmnl/polling/settings.yml trmnl/polling/*.liquid
   ```

3. In TRMNL, go to **Plugins**, open **Private Plugin**, choose **Import new**,
   and pick `stats-on-paper-polling.zip` from your home folder. TRMNL creates
   a plugin called `Stats on Paper`, with the WordPress.com sign-in already
   set up, and adds it to your playlist.
4. In the plugin, choose **Configure OAuth Settings**, paste the app's
   **Client ID** and **Client Secret**, and choose **Save** in that panel and
   then **Save** on the page.
5. Choose **Connect with OAuth**, at the top of the right-hand column. On
   WordPress.com, pick your site and approve.
6. Set **Site address** to the same site, such as `example.com`, and choose
   **Save**. TRMNL fetches the stats when you save, not when you connect, so
   if you saved an address before connecting, save again. The preview then
   shows your stats.
7. Open **Playlists** and check that the plugin is a full-screen item of its
   own, not part of a mashup.

## How it works

TRMNL signs in to WordPress.com with the `stats` scope, which reads one site's
stats and nothing else, and adds the token to each request. WordPress.com
gives the token no expiry, so the sign-in lasts until you disconnect it.
`settings.yml` polls two addresses for the site you typed. TRMNL hands their
answers to the markup as `IDX_0`, the last 30 days of views and visitors,
whose last day is today on your site's clock, and `IDX_1`, today's summary,
which names your site's UTC offset. The footer shows when TRMNL fetched them,
on that clock. `shared.liquid` reads them once for all four layouts: the full
screen, the two halves of a mashup, which keep the chart of daily views, and the
quarter, which shows today's numbers alone. `icon.svg` is the icon TRMNL lists
the plugin by.

Each install picks how often TRMNL fetches, under **Max refresh rate**: every
two hours unless you change it, and at most hourly.

If WordPress.com refuses, the screen says what WordPress.com said and what to
fix: connect again and choose the site you typed, or correct the address.
After repeated failures TRMNL stops refreshing the plugin and shows a banner
in its web app; fix the cause, then choose **Reset Health** there.

To stop TRMNL reading your stats, choose **Disconnect OAuth** in the plugin or
delete it. To end the sign-in everywhere, remove the app under **Connected
applications** in your WordPress.com account's security settings.

`tests/test_trmnl_polling.py` renders each layout against
`tests/fixtures/trmnl-polling.json`, the variables TRMNL hands the markup,
with a strict Liquid engine.
