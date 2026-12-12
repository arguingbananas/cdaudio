# Contributing

## Workflow

- Work on a branch and open a pull request into `main`. `main` is protected: changes need a code-owner review and all checks (tests on Python 3.12-3.13 and on 32-bit x86, lint, CodeQL, pip-audit, dependency review) must pass.
- History is linear: pull requests are squash-merged (or rebased), not merged with a merge commit.
- Dependabot opens weekly pull requests for the pinned dependencies and GitHub Actions.

## Before you push

```bash
python -m pip install -c requirements.txt -e ".[musicbrainz,dev,verify]"
ruff check .
ruff format --check .
pytest
```

CI also lints the workflow files with [actionlint](https://github.com/rhysd/actionlint) (the version and checksum are pinned in `.github/workflows/ci.yml`). To run it locally, download the same release and run `actionlint` from the repository root.

New or changed behaviour comes with tests in the same pull request. Tests must not call MusicBrainz, AcoustID or any other live service, and must clean up after themselves (use `tmp_path`). Use the saved responses in `tests/fixtures/`, or fakes.

## Commits and pull requests

- Write the subject in the imperative ("Add --mp3-quality") and use the body to say why the change is needed.
- Commits written with AI assistance carry a `Co-Authored-By:` trailer naming the assistant.
- Don't put personal details or private links (chat or session URLs, machine names, personal email addresses) in commits, pull requests or files. Commit with your GitHub no-reply address.
- If behavior changes, update the README in the same pull request.

## Releasing

1. In a pull request, set `__version__` in `src/cd_ripper/__init__.py` and move the CHANGELOG's Unreleased entries under a `## [X.Y.Z] - date` heading.
2. After it merges, tag the merge commit and push the tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.
3. The Release workflow (`.github/workflows/release.yml`) checks the tag matches `__version__`, builds the sdist and wheel, writes `SHA256SUMS`, records a build-provenance attestation, and opens a draft release with the CHANGELOG section as its notes.
4. Review the draft and publish it (`gh release edit vX.Y.Z --draft=false`). Immutable releases are on for this repository: once published, the tag and files can't be changed or replaced, so check the draft first. A mistake means a new patch release.

## Security

See [SECURITY.md](SECURITY.md). Never commit API keys, tokens or other secrets.
