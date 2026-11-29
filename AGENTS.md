# Agent instructions

- Keep changes focused, typed and maintainable; follow the Ruff and mypy settings in `pyproject.toml`.
- Add or update tests when behavior changes; run the relevant tests and report what you verified.
- Do not silence errors, disable checks, or use broad exception handlers without a documented reason.
- After substantial edits, run `./scripts/quality.sh --fast` and fix failures.
- Before completing a feature, commit the work on a feature branch and run `./scripts/quality.sh --full --base main`.
- Do not bypass hooks with `--no-verify`.
- Use RepoWise deterministic health, security and doc-drift checks. Do not use model-backed RepoWise commands as quality gates.
- Update documentation when behavior or public interfaces change.
