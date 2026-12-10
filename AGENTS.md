# Notes for AI agents

## Setting up Stats on Paper for someone's TRMNL

The goal: the person's WordPress.com or Jetpack site stats appear on their
TRMNL and refresh every few hours. That takes three things: a login for
their site, the TRMNL plugin's Webhook URL, and the schedule. Setup is done
when `uv run sop check` ends with `All set`. You do the terminal work. The
person does everything that needs their accounts, in their own browser.

### Ground rules

- **The person does the account steps.** They sign in, create the
  WordPress.com app, approve access, and add the TRMNL plugin. Tell them
  exactly what to enter; do not fill in or submit those pages for them.
- **Treat three things as passwords:** `WPCOM_CLIENT_SECRET`,
  `SOP_TRMNL_WEBHOOK_URL`, and the token file `sop login` writes. Do not ask
  for them in chat, print them, or commit them. Ask the person to paste them
  into `.env` themselves, and open the file for them: `open -t .env` on macOS,
  `xdg-open .env` on Linux. File browsers hide names that start with a dot,
  so they may not find it alone. Once secrets are in `.env`, do not read the
  file; run `uv run sop check`, which reports every setting as done or missing
  and never prints a secret.
- **Ask before** installing anything, which includes uv and the packages
  `uv sync` downloads into the folder, and before adding the schedule
  (a launchd job on macOS, a crontab line on Linux). One question at the
  start can cover both: say the schedule is what keeps the screen current.
- **Use the commands below as written.** Every setting is documented in
  `.env.example`; do not invent others.

### Ask first

1. The site's address, such as `example.com` or `example.wordpress.com`.
2. Which TRMNL they have, which gives `SOP_PANEL`:

   | Their TRMNL | `SOP_PANEL` |
   | --- | --- |
   | TRMNL OG, black and white | `trmnl` |
   | TRMNL OG, black, white, red, and yellow | `trmnl-bwry` |
   | TRMNL X | `trmnl-x` |

3. Whether this computer stays on most of the day. It sends the picture
   every few hours. A Mac that slept through a push sends one as soon as it
   wakes; a Linux machine skips it; while the computer is off, the TRMNL
   keeps the last picture. Step 8 says what to tell them. The schedule works
   on macOS and Linux; Windows is not covered.
4. Whether the site sells through WooCommerce. Only a store can show the
   store screen: today's sales, orders, and conversion (orders per
   visitor), over a chart of daily sales. If it is a store, ask which screen
   they want. The traffic screen, views and visitors, is the default and
   works for every site.
5. How often the screen should update: every 1, 2, 3, 4, 6, or 12 hours.
   Suggest the default, every 3 hours: the stats are daily counts, so more
   often adds little. Pushing does not wake the TRMNL or use its battery;
   the device's refresh rate in TRMNL decides that.

### Steps

Run `uv run sop check` after each step. It ends with `Ready to push` once
`sop push` can work, and with `All set` once the schedule is in too.
Until `All set` it exits with status 1; that is expected, not a failure.

1. **Get the code.** Check `git --version` and `uv --version`. On a
   Raspberry Pi, also check that `dpkg --print-architecture` prints
   `arm64`: `sop` does not support 32-bit Raspberry Pi OS. If uv is
   missing, ask, then install it with
   `curl -LsSf https://astral.sh/uv/install.sh | sh`. Clone into the home
   folder, not Documents, Desktop, or Downloads: macOS does not let scheduled
   jobs read those.

   ```console
   git clone https://github.com/Automattic/stats-on-paper.git ~/stats-on-paper
   cd ~/stats-on-paper
   uv sync --locked
   [ -f .env ] || install -m 600 .env.example .env
   chmod 600 .env
   ```

   The fourth line keeps an existing `.env`, which may already hold secrets,
   and the last makes it readable only by the person without opening it.
   Note whether `.env` existed before: step 2 depends on it.

2. **Fill in the plain settings.** In `.env`, set `WPCOM_SITE` and
   `SOP_PANEL` on their existing lines; do not add second copies. For the
   store screen (question 4), also set `SOP_COMMERCE=true`,
   `SOP_VIEW=commerce`, and `WPCOM_SCOPE=site`. WordPress.com shares a
   store's orders only with a login that has full access to the site, so in
   step 4 its approval page asks for that; tell the person why. If step 1
   created `.env`, nothing in it is secret yet, so you can edit it yourself.
   If it already existed, it may hold secrets: do not open it, but ask the
   person to set these lines, and open the file for them as the ground rules
   say. `sop check` shows the screen it will draw.

3. **WordPress.com app (the person).** Ask them to open
   https://developer.wordpress.com/apps/new and create an app. Name,
   description, and website are required and up to them; the website can be
   their site's address. The redirect URL must be exactly the one `sop check`
   prints, `http://localhost:7670/callback` by default. They leave Javascript
   Origins empty, answer the arithmetic question, and keep Type on Web; if the
   form offers an Owner, the personal one is fine. The app's page then shows
   its Client ID and Client Secret, which they paste into `.env` as
   `WPCOM_CLIENT_ID` and `WPCOM_CLIENT_SECRET`. `sop check` then shows
   `[x] WordPress.com app`.

4. **Log in.** Run `uv run sop login`. It waits up to five minutes for the
   person, so run it in the background if your tools block on a command; its
   output appears as it runs. It opens the person's browser on WordPress.com
   and prints the address to open by hand if no browser opens. They pick
   their site and choose Approve; the command prints `Token saved to` and
   ends. WordPress.com starts on the first of their sites, whichever site
   `sop login` asked for, so tell them to open the site list and pick theirs;
   with many sites, ⌘F (Ctrl+F) finds it in the open list. Confirm with
   `uv run sop fetch`, which prints the snapshot as JSON:
   `date` is the site's day, and `today.views` and `today.visitors` are its
   numbers so far; for the store screen, `commerce.sales` and
   `commerce.orders` are the store's.
   - `cannot read stats for ...`: they approved a different site; run
     `uv run sop login` again.
   - `refused it for orders`: with `WPCOM_SCOPE=stats`, the login reads only
     stats. Set `WPCOM_SCOPE=site` and run `uv run sop login` again. If it is
     already `site`, the person logs in again as one of the store's
     administrators or shop managers.
   - `has no WooCommerce data for this site`: if the site has no store, set
     `SOP_COMMERCE=false` and `SOP_VIEW=stats`. If it has one, ask the person
     to check that Jetpack is connected on it.
   - `may not read the store's data`: either the site has no store, as
     above, or they approved as someone who does not manage it. Then they
     run `uv run sop login` again as one of its administrators or shop
     managers, with a WordPress.com account connected to the site through
     Jetpack.
   - The browser cannot reach this computer (for example over SSH): the person
     runs `uv run sop login --manual` themselves and pastes the address it
     asks for.

5. **TRMNL plugin (the person).** In TRMNL they go to Plugins, search for
   **Webhook Image**, and open it. On the **Add Webhook Image** page they give
   it a name, such as `Stats on Paper`, leave the other settings as they are,
   and choose **Save**. They paste its **Webhook URL** into `.env` as
   `SOP_TRMNL_WEBHOOK_URL`, and `sop check` then says `Ready to push`. While
   they are in TRMNL, ask them to open **Playlists** and check that the plugin
   is there as its own full-screen item, not inside a mashup, where TRMNL
   would shrink it.

6. **Preview, then send.** `uv run sop render -o out.png` draws the picture
   `sop push` sends, for the same TRMNL and screen; open it for the person.
   It may reuse numbers fetched in the last few minutes, while `sop push`
   always fetches, so the figures and the time in the footer can be newer
   on the TRMNL. Then run `uv run sop push`.
   It prints `Sent the <panel> screen for <site> to TRMNL: numbers from ...`.
   The TRMNL shows it when it next wakes and reaches the plugin in its
   playlist, which depends on the device's refresh rate in TRMNL.

7. **Schedule it.** This is what keeps the screen current: without it the
   TRMNL shows the step 6 picture for good. If your question at the start did
   not cover it, ask now. From the checkout folder, run
   `uv run sop schedule`, which pushes every 3 hours, or
   `uv run sop schedule --every <hours>` with their answer to question 5. On
   macOS it adds a launchd job, on Linux a crontab line; it replaces any
   earlier Stats on Paper schedule and leaves other jobs alone. `sop check`
   then ends with `All set`. On macOS a notification says a background item
   was added; tell the person it is this schedule, listed as `sop` in Login
   Items & Extensions, and to leave it on. If they decline, go on to step 8.

8. **Hand over.** Tell the person the folder it lives in, then:
   - With the schedule: it pushes at the times `sop schedule` printed, and a
     Mac that slept through one pushes as soon as it wakes. `push.log` in
     that folder records every run, and `uv run sop schedule --remove` stops
     it.
   - Without it: the screen keeps today's first picture.
     `cd <folder> && uv run sop push` sends a fresh one, and
     `uv run sop schedule` there adds the schedule later.
   - If the computer is often asleep or off (question 3): the TRMNL keeps the
     last picture until the next push, and the time in its footer shows how
     old the numbers are.

Every `sop` error names the setting or step that fixes it. The table at the
end of `trmnl/README.md` covers the common ones.

## Changing the code

Read `CONTRIBUTING.md` (tests first, the checks CI runs) and `ARCHITECTURE.md`
(how the pieces fit, and the guardrails not to break).
