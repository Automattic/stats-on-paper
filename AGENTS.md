# Notes for AI agents

## Setting up Stats on Paper for someone's TRMNL

The goal: the person's WordPress.com, Jetpack, or Parse.ly stats appear on
their TRMNL and refresh every few hours. That takes a login for their site, or
its Parse.ly API secret, the TRMNL plugin's Webhook URL, and the schedule. Setup is done when
`uv run sop check` ends with `All set`. You do the terminal work. The person
does everything that needs their accounts, in their own browser.

### Ground rules

- **The person does the account steps.** They sign in, approve access, and
  add the TRMNL plugin. Tell them exactly what to enter; do not fill in or
  submit those pages for them.
- **Treat four things as passwords:** `SOP_TRMNL_WEBHOOK_URL`, the token
  file `sop login` writes, `PARSELY_API_SECRET`, and `WPCOM_CLIENT_SECRET`,
  which only an app of the person's own uses. Do not ask for them in chat, print them, or commit
  them. Leave the token file where `sop login` saves it. Ask the person to
  paste the others into `.env` themselves, and open the file for them:
  `open -t .env` on macOS, `xdg-open .env` on Linux. File browsers hide
  names that start with a dot, so they may not find it alone. Once secrets
  are in `.env`, do not read the file; run `uv run sop check`, which reports
  every setting as done or missing and never prints a secret.
- **Ask before** installing anything, which includes uv and the packages
  `uv sync` downloads into the folder, and before adding the schedule
  (a launchd job on macOS, a crontab line on Linux). One question at the
  start can cover both: say the schedule is what keeps the screen current.
- **Use the commands below as written.** Every setting is documented in
  `.env.example`; do not invent others.

### Ask first

1. The site's address, such as `example.com` or `example.wordpress.com`, and
   whether its stats come from WordPress.com or Jetpack, or from Parse.ly.
   Parse.ly needs a plan with the Parse.ly API and an admin who can copy its
   secret.
2. Which TRMNL they have, which gives `SOP_PANEL`:

   | Their TRMNL | `SOP_PANEL` |
   | --- | --- |
   | TRMNL OG, black and white | `trmnl` |
   | TRMNL OG, black, white, red, and yellow | `trmnl-bwry` |
   | TRMNL X | `trmnl-x` |

3. Whether this computer stays on most of the day, since it sends the
   picture every few hours. Step 7 says what to tell them. The schedule
   works on macOS and Linux; Windows is not covered.
4. Whether the site sells through WooCommerce. If it does, ask which screen
   they want: the store screen shows today's sales, orders, and conversion
   (orders per visitor) over a chart of daily sales. The traffic screen,
   views and visitors, is the default and works for every site. With
   Parse.ly there is no store screen; ask instead whether they want the
   traffic screen, with today's views and engaged minutes over a chart of
   daily views, or the posts screen, with the same figures over the day's five
   most viewed posts.
5. Which days the figures should cover: today, which is the default, the last
   7 days, or the last 30 days. A small site may prefer 7 or 30, since one
   day's numbers can be close to zero. The chart shows 30 days either way.
6. How often the screen should update: every 1, 2, 3, 4, 6, or 12 hours.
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
   store screen (question 4), also set `SOP_VIEW=commerce`. WordPress.com
   shares a store's orders only with a login that has full access to the
   site, so in step 3 the approval page asks for that; tell the person why.
   If step 1 created `.env`, nothing in it is secret yet, so you can edit it
   yourself. If it already existed,
   it may hold secrets: do not open it, but ask the person to set these
   lines, and open the file for them. `sop check` shows the screen it will
   draw.

   For the last 7 or 30 days (question 5), set `SOP_PERIOD` to `7-days` or
   `30-days`, whichever the source.

   For Parse.ly, leave `WPCOM_SITE` blank and set `SOP_SOURCE=parsely`,
   `PARSELY_SITE_ID` to the Site ID exactly as the person's Parse.ly dashboard
   shows it, usually the site's domain, and `PARSELY_TIME_ZONE` to the time zone on the
   dashboard's **Preferences** page, such as `America/New_York`. Ask the
   person for both; do not guess the time zone from theirs. `SOP_VIEW` is
   `stats` for the traffic screen and `posts` for the posts screen.

3. **Log in.** For Parse.ly there is no login: the person opens **API
   settings** in the Parse.ly dashboard's account menu and pastes the API
   secret into `.env` as `PARSELY_API_SECRET`. Confirm with
   `uv run sop fetch`, which takes longest the first time, and ask the person
   to compare the views and engaged minutes of `yesterday` in it with the same
   day in the dashboard, and whether `date` and `utc_offset` are the site's: the
   numbers look right even with a wrong time zone. It has no visitors: Parse.ly's API does not count them
   for a whole site. Then go on
   to step 4. `Parse.ly refused` means the Site ID or the secret is wrong, and
   `has no traffic` that the Site ID is not written as the dashboard shows it,
   unless the site really had no views in those days.

   For WordPress.com or Jetpack, `sop login` uses Stats on Paper's own WordPress.com app, so
   there is no app to create; if the person asks for an app of their own,
   `README.md` says how. Run `uv run sop login`. It waits up to five minutes
   for the person, so run it in the background if your tools block on a
   command. It opens the person's browser on WordPress.com and prints the
   address to open by hand. WordPress.com starts on the first of their
   sites, whichever site `sop login` asked for, so tell them to open the
   site list and pick theirs (⌘F or Ctrl+F finds it), then choose Approve.
   The command prints `Token saved to` and ends. Confirm with
   `uv run sop fetch`, which prints the snapshot as JSON: `date` is the
   site's day, and `today.views` and `today.visitors` are its numbers so
   far; for the store screen, `commerce.sales` and `commerce.orders` are the
   store's.
   - `cannot read stats for ...`: they approved a different site; run
     `uv run sop login` again.
   - `refused it for orders`: if `sop check` says the saved token reads only
     stats, run `uv run sop login` again. Otherwise the person logs in again
     as one of the store's administrators or shop managers.
   - `has no WooCommerce data for this site`: if the site has no store, set
     `SOP_VIEW=stats`. If it has one, ask the person to check that Jetpack is
     connected on it.
   - `may not read the store's data`: either the site has no store, as
     above, or they approved as someone who does not manage it. Then they run
     `uv run sop login` again as one of its administrators or shop managers,
     with a WordPress.com account connected to the site through Jetpack.
   - `Another program is using port 7670`: ask the person to close it, such
     as an earlier `sop login` still waiting, then run `uv run sop login`
     again. Not `--manual`: the browser would still bring the login to that
     program.
   - The browser cannot reach this computer (for example over SSH):
     WordPress.com sends its answer to port 7670 on the computer whose
     browser the person uses. Ask them to forward it from there, in a
     terminal they keep open until the login ends; it shows nothing while it
     runs:

     ```console
     ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:7670:localhost:7670 -L '[::1]:7670:localhost:7670' <user>@<host>
     ```

     Then run `uv run sop login` here as usual; they open the address it
     prints. If ssh cannot listen on port 7670, another program on their
     computer holds it: they close it and try again. If ssh cannot assign
     `[::1]`, their computer has no IPv6, so nothing can listen there: they
     leave out that `-L`. Only if they can't forward a port, they run
     `uv run sop login --manual` themselves and paste the address it asks
     for into that terminal, never into chat: it holds a one-time login code.

4. **TRMNL plugin (the person).** In TRMNL they go to Plugins, search for
   **Webhook Image**, and open it. On the **Add Webhook Image** page they give
   it a name, such as `Stats on Paper`, leave the other settings as they are,
   and choose **Save**. They paste its **Webhook URL** into `.env` as
   `SOP_TRMNL_WEBHOOK_URL`, and `sop check` then says `Ready to push`. Ask
   them to check under **Playlists** that the plugin is its own full-screen
   item, not inside a mashup, where TRMNL would shrink it.

5. **Preview, then send.** `uv run sop render -o out.png` draws the picture
   `sop push` sends; open it for the person. It may reuse numbers fetched in
   the last few minutes, while `sop push` always fetches, so the TRMNL can
   show newer ones. Then run `uv run sop push`, which prints
   `Sent the <panel> screen for <site> to TRMNL: numbers from ...`. The TRMNL
   shows it when it next wakes and reaches the plugin in its playlist.

6. **Schedule it.** Without it the TRMNL shows the step 5 picture for good.
   If your question at the start did not cover it, ask now. From the
   checkout folder, run `uv run sop schedule`, which pushes every 3 hours, or
   `uv run sop schedule --every <hours>` with their answer to question 6. It
   replaces any earlier Stats on Paper schedule and leaves other jobs alone.
   `sop check` then ends with `All set`. On macOS a notification says a
   background item was added; tell the person it is this schedule, listed as
   `sop` in Login Items & Extensions, and to leave it on. If they decline,
   go on to step 7.

7. **Hand over.** Tell the person the folder it lives in, then:
   - With the schedule: it pushes at the times `sop schedule` printed.
     `push.log` in that folder records every run, `uv run sop check` says
     why the last push failed if it did, and `uv run sop schedule --remove`
     stops it.
   - Without it: the screen keeps today's first picture.
     `cd <folder> && uv run sop push` sends a fresh one, and
     `uv run sop schedule` there adds the schedule later.
   - If the computer is often asleep or off (question 3): a Mac sends a
     missed push when it wakes, a Linux machine skips it, and the TRMNL keeps
     the last picture meanwhile. The time in its footer shows how old the
     numbers are.

Every `sop` error names the setting or step that fixes it. The tables at the
end of `README.md` and `trmnl/README.md` cover the common ones.

## Changing the code

Read `CONTRIBUTING.md` (tests first, the checks CI runs) and `ARCHITECTURE.md`
(how the pieces fit, and the guardrails not to break).
