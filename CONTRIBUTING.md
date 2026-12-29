# Contributing

Thanks for looking at Stats on Paper. This page covers how to set up, the
checks, and the conventions that keep the project honest about what it
draws. The design is described in [ARCHITECTURE.md](ARCHITECTURE.md).

## Set up

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```console
git clone https://github.com/Automattic/stats-on-paper.git
cd stats-on-paper
uv sync --locked
```

You do not need WordPress.com or Parse.ly credentials to work on the code. The tests run
offline and never read your `.env`.

## Run the checks

CI runs exactly these, on Python 3.11 and 3.13:

```console
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv lock --check
uv build
```

`uv run ruff format .` fixes formatting. Everything must pass before a pull
request is merged.

## Tests

- Write the test first, watch it fail, then make it pass.
- Tests are offline by construction: `tests/conftest.py` blocks
  `socket.connect` and stubs out `.env` loading. Do not add live API or
  hardware calls to the suite.
- `tests/fixtures/render-hashes.json` holds one hash per view and profile of
  the sample snapshot, and per profile of its traffic as Parse.ly has it and of
  two screens over the last 7 days, so any change that alters a pixel fails. If the
  change is intended, re-record in the same commit, which also regenerates
  the README's preview images:

  ```console
  uv run python tests/record_render_hashes.py
  ```

- Prefer a test that states a property ("a positive count always draws at
  least one pixel") over one that pins a coordinate.

## Adding things

**A panel profile.** Add it to `PROFILES` in `src/sop/render/palette.py`
with its native size, physical palette, and output mode, then re-record the
render reference. A driver is separate work under `src/sop/panels/` and must
be imported lazily, so `import sop` never needs GPIO.

**A view.** Add a compact and a large body to `VIEWS` in
`src/sop/render/layout.py`. The compact body hands a hero, its daily trend,
and a second figure to `_draw_compact_figures`; the large one hands three
figures to `_draw_headlines` and draws its chart under `_draw_chart_title`.
If the snapshot may not carry the data the view needs, raise
`UnsupportedView`, and let the CLI translate that into the setting to change.

**A data field.** Change `models.py` first, keep `schema` as the first key,
and update the sample fixture and the parser tests together. An
incompatible shape is schema 3, not a tolerant schema 2.

## Dependencies

The base runtime stays at Flask, Pillow, python-dotenv, and requests, and a
new dependency needs prebuilt `aarch64` wheels for the Raspberry Pi; see
"Decisions not to reopen" in [ARCHITECTURE.md](ARCHITECTURE.md).

## Documentation

When behaviour changes, update whichever of these it touches in the same pull
request: `README.md`, `.env.example`, `CHANGELOG.md`, `ARCHITECTURE.md`,
`trmnl/README.md`, and `AGENTS.md`.

## Commits and pull requests

- Use [Conventional Commits](https://www.conventionalcommits.org/) in the
  imperative mood: `fix: keep the zero rule out of the bars`.
- Keep pull requests small and single-purpose. A visual change should come
  with a before-and-after preview.
- Never commit `.env`, a token file, a real snapshot, or raw API responses
  with real site data. Fixtures use invented sites.
- Pull requests are squash-merged, so each lands on `main` as one commit
  titled like a commit: give the pull request a Conventional Commits title.

## Versions

Every pull request bumps the version, following
[Semantic Versioning](https://semver.org/). A change that breaks a setup, a
setting, or the snapshot's schema bumps the major version (1.0.0 to 2.0.0);
a new command, setting, or screen bumps the minor (1.0.0 to 1.1.0); anything
else bumps the patch (1.0.0 to 1.0.1).

1. Set `version` in `pyproject.toml` and `__version__` in
   `src/sop/__init__.py`, then run `uv lock`.
2. In `CHANGELOG.md`, put the pull request's entries under a new
   `## [X.Y.Z] - YYYY-MM-DD` heading below `## [Unreleased]`, and add its
   compare link at the bottom.
3. If another pull request merges first, rebase and bump again from the
   version it left on `main`.
4. After the merge, tag the commit on `main` as `vX.Y.Z` and push the tag,
   so the CHANGELOG link works.

`tests/test_imports.py` fails when the versions in `pyproject.toml`,
`sop.__version__`, and the CHANGELOG disagree, and CI's `uv lock --check`
when `uv.lock` was not updated.

A pull request that changes only CI, the Dependabot config, or the `dev`
dependency group skips the bump, because nothing a user installs changes.
Dependabot's monthly pull request often also moves runtime packages in
`uv.lock`, which `uv sync --locked` installs. If it does, push a commit to
it that bumps the patch version and names those packages in the CHANGELOG
before merging.

## Security and licence

Report security problems as described in [SECURITY.md](SECURITY.md), not in
the issue tracker. Contributions are licensed under GPL-2.0-or-later, the same
as the project.
