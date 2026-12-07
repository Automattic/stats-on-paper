# Notes for AI agents

## Setting up Stats on Paper for someone's TRMNL

The goal: the person's WordPress.com or Jetpack site stats appear on their
TRMNL and refresh every hour. You do the terminal work. The person does
everything that needs their accounts, in their own browser.

### Ground rules

- **The person does the account steps.** They sign in, create the
  WordPress.com app, approve access, and add the TRMNL plugin. Tell them
  exactly what to enter; do not fill in or submit those pages for them.
- **Treat three things as passwords:** `WPCOM_CLIENT_SECRET`,
  `SOP_TRMNL_WEBHOOK_URL`, and the token file `sop login` writes. Do not ask
  for them in chat, print them, or commit them. Ask the person to paste them
  into `.env` themselves, and open the file for them if you can. Once secrets
  are in `.env`, do not read the file; run `uv run sop check`, which reports
  every setting as done or missing and never prints a secret.
- **Ask before** installing anything and before changing their crontab.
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

3. The site's timezone as an IANA name, such as `Europe/Madrid`, so "today"
   starts when the site's day does. Offer this computer's timezone as the
   default.
4. Whether this computer stays on most of the day. The schedule below works
   on macOS and Linux; Windows is not covered.

### Steps

Run `uv run sop check` after each step. It ends with `Ready to push` when
`sop push` can work.

1. **Get the code.** Check `git --version` and `uv --version`. If uv is
   missing, ask, then install it with
   `curl -LsSf https://astral.sh/uv/install.sh | sh`. Clone into the home
   folder, not Documents, Desktop, or Downloads: macOS does not let scheduled
   jobs read those.

   ```console
   git clone https://github.com/Automattic/stats-on-paper.git ~/stats-on-paper
   cd ~/stats-on-paper
   uv sync --locked
   cp .env.example .env
   ```

2. **Fill in the plain settings.** In `.env`, set `WPCOM_SITE`, `SOP_PANEL`,
   and `SOP_TZ` on their existing lines; do not add second copies. Nothing in
   `.env` is secret yet, so you can edit it yourself.

3. **WordPress.com app (the person).** Ask them to open
   https://developer.wordpress.com/apps/new and create an app. Name,
   description, and website are up to them. The redirect URL must be exactly
   the one `sop check` prints, `http://localhost:7670/callback` by default.
   Then they paste the app's Client ID and Client Secret into `.env` as
   `WPCOM_CLIENT_ID` and `WPCOM_CLIENT_SECRET`. `sop check` then shows
   `[x] WordPress.com app`.

4. **Log in.** Run `uv run sop login` where you can see its output. It opens
   the person's browser on WordPress.com and waits up to five minutes. They
   pick their site and choose Approve; the command prints `Token saved to`.
   Confirm with `uv run sop fetch`, which prints today's numbers as JSON.
   - `cannot read stats for ...`: they approved a different site; run
     `uv run sop login` again.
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

6. **Preview, then send.** `uv run sop render -o out.png` writes exactly the
   picture `sop push` sends; open it for the person. Then run `uv run sop push`.
   It prints `Sent the <panel> screen for <site> to TRMNL: numbers from ...`.
   The TRMNL shows it when it next wakes and reaches the plugin in its
   playlist, which depends on the device's refresh rate in TRMNL.

7. **Schedule it (ask first).** From the checkout folder, run the line in step
   4 of `trmnl/README.md`. It replaces any earlier Stats on Paper line and
   leaves other cron jobs alone. `crontab -l` then shows it, and `sop check`
   shows `[x] Hourly schedule`.

8. **Hand over.** Tell the person: the folder it lives in, that it pushes at 17
   minutes past each hour while the computer is awake, that `push.log` in that
   folder records every run, and how to stop it (in `trmnl/README.md`).

Every `sop` error names the setting or step that fixes it. The table at the
end of `trmnl/README.md` covers the common ones.

## Changing the code

Read `CONTRIBUTING.md` (tests first, the checks CI runs) and `ARCHITECTURE.md`
(how the pieces fit, and the guardrails not to break).
