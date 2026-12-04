# Contribute to Holoscan CLI

Welcome to Holoscan CLI! We're glad that you're considering contributing to the platform.

Holoscan CLI is released on GitHub as open source software to better support the community and facilitate feedback.

## Reporting Feedback

Community feedback helps us improve the Holoscan CLI to better meet user needs. We use GitHub [Issues](https://github.com/nvidia-holoscan/holoscan-cli/issues) to track feedback and problems over time, as well as to provide
limited support to Holoscan CLI users.

Consider reviewing existing issues or opening a new issue if you:

- Have a question about using a Holoscan CLI feature
- Notice errors or unexpected behavior coming from Holoscan CLI
- Have an idea for a change that might benefit other users

When reporting an error, please include relevant details that will help our team investigate the issue. Details might include:

- A summary of the problem
- The behavior you have observed
- The behavior you expected
- Details about your PC, including the architecture (x86_64 or arm64) and GPU
- The version of Holoscan CLI where you observed the problem
- Any relevant logs or images to help investigate the issue

You can also refer to the [Discussions](https://github.com/nvidia-holoscan/holoscan-cli/discussions) section for support questions and community discussions.

For Holoscan SDK related issues, visit [NVIDIA Developer Forums](https://forums.developer.nvidia.com/c/healthcare/holoscan-sdk/) for support questions and community discussions.

## Suggesting Changes

Users are welcome to suggest code changes to Holoscan CLI in the form of [Issues](https://github.com/nvidia-holoscan/holoscan-cli/issues) or [Pull Requests](https://github.com/nvidia-holoscan/holoscan-cli/pulls).

### Issues

Please open a new [issue](https://github.com/nvidia-holoscan/holoscan-cli/issues) if you'd like to request a new feature
or propose a feature design. You can tag a specific community maintainer in your post with "@", or we'll update
when we've had a chance to review your post.

### Pull Requests

While we primarily develop Holoscan CLI internally, we also accept external contributions that help move the platform
forward. We typically favor contributions that aim to fix an existing issue or improve documentation, but we'll also integrate new features
and enhancements when they're aligned with the Holoscan CLI vision. Please check in with the development team to propose your idea before spending time working on new features. This will help prevent duplicate effort and avoid spending time on features that would be unlikely to be merged.

You might contribute to Holoscan CLI to help us address fixes earlier in our development cycle, or to suggest improvements to Holoscan CLI that you believe would broadly benefit the Holoscan community.

Holoscan CLI follows a monthly release process that includes internal quality assurance. To add a fix or feature,
we request that you [fork](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/working-with-forks/fork-a-repo) Holoscan CLI, develop in a branch, and submit your change as a [pull request](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-a-pull-request) against the latest Holoscan CLI release commit. If we accept your submission after external discussion, we will integrate those changes within our internal development and credit you in Git commit history. Any changes that we accept from community contributions will undergo quality assurance testing before they are included in the next Holoscan CLI release.

**Note**: We recommend that new GitHub users read GitHub's [Getting Started](https://docs.github.com/en/get-started/start-your-journey) guide before opening their first pull request.

## Sign off your commits

We require that all contributors sign off on their commits. This certifies that
the contribution is your original work, or you have rights to submit it under
the same license, or a compatible license.

Any contribution containing commits that are not signed-off will not be accepted.

Every contribution commit must include a `Signed-off-by` trailer. Add it with:

```bash
git commit -s -m "Describe your change"
```

This appends a trailer using your configured Git name and email address:

```text
Signed-off-by: Your Name <your@email.com>
```

The sign-off certifies the
[Developer Certificate of Origin](https://developercertificate.org/): you have
the right to submit the contribution under the repository's
[Apache 2.0 license](LICENSE).

### Full text of the DCO

The certificate below is also published at <https://developercertificate.org/>.

```text
Developer Certificate of Origin
Version 1.1

Copyright (C) 2004, 2006 The Linux Foundation and its contributors.

Everyone is permitted to copy and distribute verbatim copies of this
license document, but changing it is not allowed.


Developer's Certificate of Origin 1.1

By making a contribution to this project, I certify that:

(a) The contribution was created in whole or in part by me and I
    have the right to submit it under the open source license
    indicated in the file; or

(b) The contribution is based upon previous work that, to the best
    of my knowledge, is covered under an appropriate open source
    license and I have the right under that license to submit that
    work with modifications, whether created in whole or in part
    by me, under the same open source license (unless I am
    permitted to submit under a different license), as indicated
    in the file; or

(c) The contribution was provided directly to me by some other
    person who certified (a), (b) or (c) and I have not modified
    it.

(d) I understand and agree that this project and the contribution
    are public and that a record of the contribution (including all
    personal information I submit with it, including my sign-off) is
    maintained indefinitely and may be redistributed consistent with
    this project or the open source license(s) involved.
```

## Documentation ownership

`README.md` introduces standalone usage; `CLI_REFERENCE.md` describes command
behavior; `CONFIGURATION.md` owns configuration and precedence. Keep those
references consistent with the installed CLI's help and implementation.
`AGENTS.md` provides contributor instructions for agents working in this repo.
Generated modules use the developer documentation in the packaged template;
downstream wrappers document their own repository-specific behavior.

Documentation-only changes should pass pre-commit and have their commands and
links checked. They do not require unrelated SDK/GPU builds.

## Source layout

```text
src/holoscan_cli/
  cli.py              top-level argparse + dispatch (HoloscanCLI)
  project_context.py  source-project discovery and standalone Module contracts
  status.py           `status` display
  system_check.py     `env-check` host checks
  version/            `version` command
  commands/           one file per subcommand + a central registry
  container/          HoloscanContainer + docker arg helpers + parser builders
  cmake/              packaged CMake support copied into standalone Modules
  utils/              shared helpers, e.g. io.py, sdk.py, docker.py,
                      project.py (effective-configuration reporting),
                      env_info.py, holohub.py
  setup_scripts/      bundled bash scripts backing `setup --scripts` and
                      `build-container --extra-scripts`
  metadata/           project metadata JSON schemas
  templates/module/   standalone Module cookiecutter
  templates/application/  C++ or Python application cookiecutter
  testing/            CTest helpers shipped in the wheel
```

## Local development

Verifying changes locally before pushing keeps the CI feedback loop short and
avoids tying up shared runners.

### Set up the development environment

Python 3.11–3.14 and [Poetry 2.0+](https://python-poetry.org/docs/#installation)
are required. From a fresh clone:

```bash
poetry install --with test
pre-commit install                         # installs the local Git hooks
```

`poetry install --with test` mirrors the exact dependency set the `Code Check`
workflow installs, so passing locally is a strong signal.

The test dependencies require pre-commit 4.7+ and nodeenv 1.11.1+, which
excludes Node prereleases from automatic selection. Repository and generated
module hooks select the current Node LTS release. New hook environments can
select a newer LTS major; cached environments retain their installed runtime
until refreshed. Changing the CLI template affects newly created modules.

### Run the same checks CI runs

```bash
pre-commit run --all-files                 # ruff + black + isort + markdownlint
                                           # + codespell + yaml/json/toml linters
                                           # + cmakelint. Catches every lint
                                           # failure `Code Check` would catch.
poetry run pytest -q                       # run the unit test suite.
```

If `pre-commit run --all-files` passes locally, `Code Check`'s `pre-commit`
job will pass on push. If `poetry run pytest` passes, the `test` matrix will
pass on the same Python version locally (CI also runs 3.11 / 3.12 / 3.13 / 3.14;
for full matrix coverage either use the Python you don't normally use,
or rely on CI).

### Check documentation links

The `Check URLs` workflow runs on pull requests, pushes to `main`, and weekly.
It scans all Markdown documentation, including `.github/`, so renaming a file
or heading also checks unchanged pages linking to it. Raw Cookiecutter output
is excluded because its paths and headings require rendering first. Absolute
links to files in this repository are checked against the current checkout,
so new documentation can be validated before it reaches `main`.

Run the same local file and heading checks with Lychee 0.24.2:

```bash
lychee --config .github/lychee.toml --root-dir "$PWD" \
  --remap "^https://github\.com/nvidia-holoscan/holoscan-cli/blob/main/(.*)$ file://$PWD/\$1" \
  --offline --include-fragments '**/*.md' '.github/**/*.md'
```

Check external URLs separately:

```bash
lychee --config .github/lychee.toml --root-dir "$PWD" \
  --remap "^https://github\.com/nvidia-holoscan/holoscan-cli/blob/main/(.*)$ file://$PWD/\$1" \
  --scheme https --scheme http '**/*.md' '.github/**/*.md'
```

Local files and anchors must resolve. External checks follow HoloHub's policy
of accepting HTTP 403 and 429 for bot restrictions and rate limits; these
statuses do not prove that the destination content is accessible. Add only
narrow, explained exclusions when a link cannot be checked automatically.

### Smoke-test the installed wheel

The `smoke-test` job in `Code Check` rebuilds the wheel, installs it into a
fresh venv on Python 3.12, 3.13, and 3.14, and runs `.github/scripts/smoke_test.sh`.
To reproduce locally:

```bash
poetry build                                          # writes dist/*.whl, dist/*.tar.gz
python -m venv /tmp/holoscan-cli-smoke
/tmp/holoscan-cli-smoke/bin/pip install dist/*.whl
.github/scripts/smoke_test.sh /tmp/holoscan-cli-smoke/bin
```

The script exercises `--help`, the `version`/`lint`/`list`/`modes` surfaces
against the in-tree smoke fixture at `tests/fixtures/holohub_smoke/`, and the
negative surface (removed commands, legacy console scripts). The fixture is
one application whose `metadata.json` validates against the application
schema. To point the CLI at it directly from your shell:

```bash
HOLOSCAN_CLI_ROOT=tests/fixtures/holohub_smoke /tmp/holoscan-cli-smoke/bin/holoscan list
HOLOSCAN_CLI_ROOT=tests/fixtures/holohub_smoke /tmp/holoscan-cli-smoke/bin/holoscan modes smoke_app
```

## Triggering CI

- **Every push to any branch** runs `Code Check` (`.github/workflows/main.yaml`)
  — pre-commit, the pytest matrix, wheel/sdist build, wheel-content asserts,
  and the installed-wheel smoke test.
- **Pull requests** additionally run `CodeQL Advanced`
  (`.github/workflows/codeql.yaml`) and `Dependency review`
  (`.github/workflows/dependency-review.yml`).
- **Manual TestPyPI release** is the `Release` workflow
  (`.github/workflows/release.yaml`). Dispatch it via the CLI:

  ```bash
  gh workflow run release.yaml --ref release/X.Y.Z \
    -f version=vX.Y.Z -f alpha=1 -f ga=false     # produces X.Y.Za1
  ```

  The dispatch creates `refs/tags/vX.Y.Z` at the dispatch SHA, builds, smokes,
  publishes to TestPyPI, re-installs from `test.pypi.org/simple/` and re-smokes,
  and deletes the temporary base tag when `ga=false`. Use `alpha=N` for
  integration alphas, `rc=N` for release candidates, or `ga=true` for the final
  version; those selectors are mutually exclusive. The workflow never publishes
  to public PyPI. See [`.github/CI.md`](./.github/CI.md) for the full release
  branch, promotion, and tagging runbook.

If you need to introduce or bump a third-party Action, see
[`.github/CI.md`](./.github/CI.md#github-actions-allowlist) — the repo's
org-level Actions allowlist gates which references are usable.

## Tracking Development

We take all community feedback into consideration. If we don't believe a proposed change aligns with our direction for Holoscan CLI, or if we don't expect we can prioritize a task within a reasonable time frame, we'll let you know by appropriately labeling or closing the issue or pull request with an explanatory comment.

For items that we do plan to pursue or integrate, we use
[GitHub Milestones](https://github.com/nvidia-holoscan/holoscan-cli/milestones)
to communicate our release planning. We will add community issues and pull requests to the approximate monthly release
milestone when we expect to pursue that development. Issues that we mark as "needs triage" are not part of a milestone
and will be revisited once each month to determine our priorities.

## Additional Information

Please refer to the project [README](/README.md) document for additional developer information. Happy coding!
