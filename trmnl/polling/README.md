# Stats on a TRMNL, fetched by TRMNL

> **Status:** an experiment. `sop push` in the [TRMNL guide](../README.md) is
> the supported way to put your stats on a TRMNL.

This folder is a TRMNL private plugin that asks WordPress.com for your stats
itself. TRMNL fetches them every hour on its own servers and draws the screen
from `full.liquid`, so no computer of yours has to stay on. The cost is that
TRMNL keeps your WordPress.com token, and TRMNL's framework draws the screen
instead of `sop`'s renderer.

## What you need

- **TRMNL's Developer edition**, which private plugins need.
- **A WordPress.com token for your site.** Follow "Install" and "Connect your
  site" in the [main README](../../README.md) once, so that `uv run sop fetch`
  prints your numbers. The token `sop login` saved is the one TRMNL will use.
  It can read your site's stats and nothing else.

## Set it up

1. Make the file TRMNL imports. From the `stats-on-paper` folder:

   ```console
   zip -j ~/stats-on-paper-polling.zip trmnl/polling/settings.yml trmnl/polling/full.liquid
   ```

2. In TRMNL, go to **Plugins**, open **Private Plugin**, and import
   `stats-on-paper-polling.zip` from your home folder. TRMNL creates a plugin called
   `Stats on Paper` and adds it to your playlist.
3. In the plugin's settings, set **Site address** to your site, such as
   `example.com`.
4. Copy your token without showing it on screen. On a Mac, from the
   `stats-on-paper` folder:

   ```console
   uv run python -c 'from sop.auth import load_access_token, saved_token_path; from sop.config import load_config; print(load_access_token(saved_token_path(load_config())), end="")' | pbcopy
   ```

   Paste it into **WordPress.com access token**, then save.
5. Open **Playlists** and check that the plugin is a full-screen item of its
   own, not part of a mashup.

## How it works

`settings.yml` polls two WordPress.com addresses with your token in an
`Authorization` header. TRMNL hands their answers to the markup as `IDX_0`,
the last 30 days of views and visitors, whose last day is today on your site's
clock, and `IDX_1`, today's summary, which names your site's UTC offset. The
footer shows when TRMNL fetched them, on that clock, and turns red with
`Refresh delayed` once they are more than two hours old.

If WordPress.com refuses the token, the screen says what WordPress.com said.
After repeated failures TRMNL stops refreshing the plugin and shows a banner
in its web app; fix the cause, then choose **Reset Health** there.

To stop TRMNL using the token, delete the plugin. To make the token useless
everywhere, `sop` included, remove the app under **Connected applications** in
your WordPress.com account's security settings.

`tests/test_trmnl_polling.py` renders `full.liquid` against
`tests/fixtures/trmnl-polling.json`, the variables TRMNL hands the markup,
with a strict Liquid engine.
