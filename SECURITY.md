# Security

Please do not report security problems through GitHub issues.

Automattic runs a bug bounty programme on HackerOne. Report anything you find
in this project there: <https://hackerone.com/automattic>. The programme page
explains what is in scope and how disclosure works.

Things worth knowing when you assess this project:

- The OAuth token is stored in a file with mode `0600` under `~/.config/sop/`,
  with only the fields the app needs. It doesn't expire, and deleting the
  file doesn't revoke it: revoke it on WordPress.com, under
  [Connected applications](https://wordpress.com/me/security/connected-applications).
  Every computer where you logged in to the same site with the same app
  shares that token, so revoking it logs them all out.
- `sop login` uses Stats on Paper's own WordPress.com app, client ID 155360,
  unless `WPCOM_CLIENT_ID` names another. It is a Native app: its ID is
  public, WordPress.com asks it for no secret, and it registers only
  `http://localhost:7670/callback`. A login reads one site's stats, or, for
  the store screen, has full access to that one site. Automattic owns the
  app; deleting it would log out every install that uses it.
- The WordPress.com OAuth server `sop` uses has no PKCE and the shared app
  has no secret, so whoever gets the code in the address WordPress.com sends
  the browser back to can trade it for a token, within 10 minutes and before
  `sop` does. WordPress.com's OAuth 2.1 server has PKCE, but its tokens work
  only for WordPress.com's MCP endpoints, not the REST API that serves stats.
  While `sop login` waits, it listens on both 127.0.0.1 and ::1, so on macOS
  and Linux the answer reaches it and no other program. Only an answer with
  its own `state` ends the wait, and it stops before opening the browser if
  it cannot listen on both. Close the approval tab once it has ended: a
  later approval goes to whatever listens on the port then.
- WordPress.com shows its approval page for every login with this app, even
  after an earlier approval, and anyone can start one, so approve only a
  login you started. Over SSH, for example on a Raspberry Pi, forward the
  port from the computer whose browser you use, then run `sop login` as
  usual:

  ```console
  ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:7670:localhost:7670 -L '[::1]:7670:localhost:7670' <user>@<pi>
  ```

  On macOS and Linux, ssh then holds both addresses on that computer, or
  refuses to start if another program has one. `sop login --manual` leaves
  the port on that computer unguarded, so use it only when you can't forward
  a port, and paste the address it asks for only into that `sop`. On a
  computer other people use, an app of your own of Type Web is safer: its
  code is no use without its secret.
- What TRMNL stores depends on how it gets the stats. With `sop push` it is
  the pictures and the Webhook URL, which can change what your TRMNL shows
  but cannot read your stats. With the
  [polling plugin](trmnl/polling/README.md#if-the-sign-in-may-have-leaked) it
  is your WordPress.com app's secret and a token that reads one site's stats
  and doesn't expire; its guide says how to replace them.
- With `SOP_SOURCE=parsely`, `PARSELY_API_SECRET` in `.env` reads all of the
  site's Parse.ly stats, and may do whatever else Parse.ly's API lets a site
  do. If it may have leaked, an admin rotates it in the dashboard's API
  settings and then expires the previous secret, which otherwise keeps working
  for a grace period of up to 30 days. Parse.ly's API takes the secret in the
  address of each request, so `sop` never logs or repeats that address, sends
  it only over HTTPS, and follows no redirect.
- `sop serve` is Flask's development server. Without `SOP_SERVE_TOKEN` set,
  the CLI refuses to bind to anything but localhost, and the server answers
  only requests addressed to localhost. Exposed further, it is meant to sit
  behind an HTTPS proxy.
- The test suite blocks network access, so nothing in `tests/` can leak a token.
