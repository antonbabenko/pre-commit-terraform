# Project structure

This is a map of the repository for contributors. Hook *usage* stays in the [README](../README.md). How to add a hook, run tests, and open a PR is in [`.github/CONTRIBUTING.md`](../.github/CONTRIBUTING.md).

## Layout

### Bash hooks

| Path | Role |
| --- | --- |
| `hooks/` | Bash hooks entry points (`<hook_name>.sh`). Shared internal files starts from the undersore, e.g. `_common.sh` |
| `tools/install/` | Per-tool install scripts. Used when building the Docker image and at hook run-time by `--hook-config=--tool-version=X.Y.Z` |

### Python hooks

| Path | Role |
| --- | --- |
| `src/pre_commit_terraform/` | Python package: CLI parsing, subcommand dispatch, and `terraform_docs_replace` |
| `pyproject.toml` / `hatch.toml` | Python project and build config |

### Used by both & other

| Path | Role |
| --- | --- |
| `.pre-commit-hooks.yaml` | Hook definitions consumed by the [pre-commit framework](https://pre-commit.com/) and [prek](https://prek.j178.dev/) |
| `tests/pytest/` | `pytest` tests: unit tests for the Python package and black-box tests for the shell hooks |
| `tox.ini` | Test environment matrix |
| `tools/entrypoint.sh` | Docker image entrypoint |
| `.github/workflows/ci-cd.yml` | CI checks, Python package builds, and tox tests |
| `.github/workflows/build-image-test.yaml` / `.github/workflows/build-image.yaml` | Docker image build checks and publishing |
| `.github/workflows/release.yml` | Releases for qualifying changes pushed to `master`, or manual dispatch |

## Hook types

**Shell hooks** live in `hooks/<hook_name>.sh`:

- Source `_common.sh` for `--args`, `--hook-config`, `--env-vars`, env expansion, `__GIT_WORKING_DIR__`, parallelism, and `terraform init`
- Define `per_dir_hook_unique_part()` for per-directory work
- Call `common::per_dir_hook` instead of splitting arguments by hand

**Python hooks** run as `python -m pre_commit_terraform <subcommand>`:

- Modules live under `src/pre_commit_terraform/`
- Each subcommand implements `invoke_cli_app()`, `populate_argument_parser()`, and `CLI_SUBCOMMAND_NAME`
- Register new subcommands in `_cli_subcommands.py` and add a hook entry in `.pre-commit-hooks.yaml`

## Local checks

Install pre-commit and run the repo's own hooks before you push. Python tests run with `tox -qq`. Do not hand-edit `CHANGELOG.md`; releases own that file.
