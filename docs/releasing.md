# Releasing

A release is a tag `vX.Y.Z` on `main` whose version matches
`src/npuzoo/__init__.py`. Pushing the tag runs two workflows:

- **release** (`.github/workflows/release.yml`) creates the GitHub release with
  the standalone doctor and its SHA-256 attached, so this address always serves
  the latest released copy, and GitHub counts its downloads:

      https://github.com/npuzoo/npuzoo/releases/latest/download/npuzoo-doctor.py

  The copy on `main` stays where it was, for anyone who wants the newest:
  `https://raw.githubusercontent.com/npuzoo/npuzoo/main/standalone/npuzoo-doctor.py`.

- **pypi** (`.github/workflows/pypi.yml`) builds the sdist and wheel, checks
  them with `twine check`, makes sure the wheel carries `npuzoo/data/*.json`,
  installs it in a clean venv and runs it. It publishes to PyPI only when the
  repository variable `PYPI_PUBLISH` is `true`.

## Steps

1. Move the `Unreleased` notes in `CHANGELOG.md` under `## X.Y.Z — date`.
2. Bump `__version__` in `src/npuzoo/__init__.py`.
3. `python tools/build_standalone.py` and `python tools/build_manifest.py`; commit.
4. `pytest tests -q`, push `main`, wait for CI.
5. `git tag vX.Y.Z && git push origin vX.Y.Z`.

## Turning on PyPI publishing (once)

PyPI Trusted Publishing: the workflow proves who it is with a short-lived
OIDC token from GitHub, so no PyPI API token is stored in the repository.

1. The maintainer signs up at https://pypi.org/account/register/ and turns on
   two-factor authentication (PyPI requires it to publish).
2. On https://pypi.org/manage/account/publishing/ add a **pending publisher**:
   - PyPI project name: `npuzoo`
   - Owner: `npuzoo`
   - Repository name: `npuzoo`
   - Workflow name: `pypi.yml`
   - Environment name: `pypi`
3. In the GitHub repository settings, under Secrets and variables → Actions →
   Variables, add `PYPI_PUBLISH` = `true`. Optionally, under Environments →
   `pypi`, require a reviewer so every upload waits for a click.
4. The next tag publishes. The pending publisher becomes the project's
   publisher on the first upload.
