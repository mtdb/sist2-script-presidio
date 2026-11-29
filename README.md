# sist2-script-presidio

sist2-script-presidio

## Requirements

- Python 3.13+
- [uv](https://docs.astral.sh/uv/)
- [RepoWise](https://pypi.org/project/repowise/) for the Git hooks and full gate

## Setup

```sh
git init -b main
uv sync
uv tool install repowise
repowise init --yes --no-prose --no-editor-setup
git add .
git commit -m "Initial project"
uv run pre-commit install --install-hooks
uv run pre-commit install --hook-type pre-push
```

Commit `uv.lock` to reproduce dependency versions. Use `uv run pytest` to run tests.

## Quality

```sh
./scripts/quality.sh --fast
./scripts/quality.sh --full --base main
```

The fast gate runs Ruff lint and formatting, mypy and pytest. The full gate also
runs RepoWise health, security and documentation drift checks against the base.
Run it on a feature branch with committed changes and a clean working tree. Set
`BASE` or pass `--base` when the default branch has another name. Hooks are local
and must be installed in each clone. The optional GitHub workflow runs the fast
checks; configure branch protection if these checks must be required.

## Agent instructions

`AGENTS.md` describes the quality rules for coding agents. OpenCode can connect
to RepoWise using the portable configuration in `opencode.jsonc`.
