# Stats on a TRMNL, fetched by TRMNL

This folder is an experiment: `sop push` in the [TRMNL guide](../README.md)
is the supported way to put your stats on a TRMNL.

It is a TRMNL private plugin that asks WordPress.com for your stats itself.
You connect WordPress.com once in TRMNL; TRMNL then fetches your stats on its
own servers and draws the screen, so no computer of yours has to stay on. In
return, TRMNL keeps the WordPress.com sign-in, and TRMNL's framework draws
the screen instead of `sop`'s renderer.

## What you need

- **TRMNL's Developer edition**, which private plugins need.
- **A WordPress.com app of your own**, of Type Web, since TRMNL keeps its
  secret. Create one at https://developer.wordpress.com/apps/new with the
  redirect URL from step 1 below; its page shows the Client ID and Client
  Secret.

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

TRMNL signs in to WordPress.com with the `stats` scope, which reads one
site's stats and nothing else. The token has no expiry, so the sign-in lasts
until you disconnect it. `settings.yml` polls two addresses for the site you
typed, which TRMNL hands the markup as `IDX_0`, the last 30 days of views
and visitors, and `IDX_1`, today's summary with the site's UTC offset.
`shared.liquid` reads them once for all four layouts: the full screen, the
two halves of a mashup, which keep the chart, and the quarter, which shows
today's numbers alone. **Max refresh rate** sets how often TRMNL fetches:
every two hours unless you change it, and at most hourly.

If WordPress.com refuses, the screen says what to fix. After repeated
failures TRMNL stops refreshing the plugin and shows a banner in its web
app; fix the cause, then choose **Reset Health** there.

To stop TRMNL reading your stats, choose **Disconnect OAuth** in the plugin
or delete it. To end the sign-in everywhere, remove the app under **Connected
applications** in your WordPress.com account's security settings.

## If the sign-in may have leaked

TRMNL keeps your WordPress.com app's Client Secret and the token from the
sign-in. If someone else may have seen them, replace both, in this order:

1. On WordPress.com, under
   [Connected applications](https://wordpress.com/me/security/connected-applications),
   remove every entry for the app. That ends its tokens, including any from
   `sop login` with the same app.
2. Open the app at https://developer.wordpress.com/apps/ and choose
   **Reset Key**.
3. In the plugin, choose **Configure OAuth Settings**, paste the new
   **Client Secret**, and choose **Save** in that panel and then **Save** on
   the page. If `.env` names the same app, change `WPCOM_CLIENT_SECRET` too.
4. Choose **Connect with OAuth**, approve your site, and choose **Save**.

Removing the app comes first because the other steps leave the old token
working. A new secret does not end the tokens an app already has, and while
one exists, WordPress.com gives the same token to anyone who connects the
same account, site, and app again.

`tests/test_trmnl_polling.py` renders each layout against
`tests/fixtures/trmnl-polling.json`, the variables TRMNL hands the markup,
with a strict Liquid engine.
