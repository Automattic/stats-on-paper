# Security

Please do not report security problems through GitHub issues.

Automattic runs a bug bounty programme on HackerOne. Report anything you find
in this project there: <https://hackerone.com/automattic>. The programme page
explains what is in scope and how disclosure works.

Things worth knowing when you assess this project:

- The OAuth token is stored in a file with mode `0600` under `~/.config/sop/`,
  with only the fields the app needs.
- `sop login` uses Stats on Paper's own WordPress.com app, client ID 155360,
  unless `WPCOM_CLIENT_ID` names another. It is a Native app: its ID is
  public, WordPress.com asks it for no secret, and it registers only
  `http://localhost:7670/callback`. A login reads one site's stats, or, for
  the store screen, has full access to that one site. Automattic owns the
  app; deleting it would log out every install that uses it.
- WordPress.com's OAuth has no PKCE and the shared app has no secret, so
  whoever gets the code in the address WordPress.com sends the browser back
  to can trade it for a token, within 10 minutes and before `sop` does. While
  `sop login` waits, it listens on both 127.0.0.1 and ::1, so on macOS and
  Linux the answer reaches it and no other program. Only an answer with its
  own `state` ends the wait, and it stops before opening the browser if it
  cannot listen on both. Close the approval tab once it has ended: a later
  approval goes to whatever listens on the port then. Anyone can start a
  login with this app and its "Stats on Paper" approval page, so approve
  only a login you started, and paste the address `sop login --manual` asks
  for only into that `sop`. On a computer other people use, an app of your
  own of Type Web is safer: its code is no use without its secret.
- `sop serve` is Flask's development server. Without `SOP_SERVE_TOKEN` set,
  the CLI refuses to bind to anything but localhost, and the server answers
  only requests addressed to localhost. Exposed further, it is meant to sit
  behind an HTTPS proxy.
- The test suite blocks network access, so nothing in `tests/` can leak a token.
