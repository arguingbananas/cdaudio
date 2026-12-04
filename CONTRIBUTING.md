# Contributing

## Workflow

- Work on a branch and open a pull request into `main`. `main` is protected: changes need a code-owner review and all checks (tests on Python 3.11-3.13, lint, CodeQL, pip-audit, dependency review) must pass.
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

Tests must not call MusicBrainz, AcoustID or any other live service, and must clean up after themselves (use `tmp_path`). Use the saved responses in `tests/fixtures/`, or fakes.

## Commits and pull requests

- Write the subject in the imperative ("Add --mp3-quality") and use the body to say why the change is needed.
- Commits written with AI assistance carry a `Co-Authored-By:` trailer naming the assistant.
- Don't put personal details or private links (chat or session URLs, machine names, personal email addresses) in commits, pull requests or files. Commit with your GitHub no-reply address.
- If behavior changes, update the README in the same pull request.

## Security

See [SECURITY.md](SECURITY.md). Never commit API keys, tokens or other secrets.
