# Contributing to ALumenans

## Setup

You need [uv](https://docs.astral.sh/uv/) and `make`. uv downloads Python 3.13 if you do not have it.

```bash
make install        # create .venv and install dependencies; also installs the alumenans package (in editable mode)
make run            # start the app
make test           # run the test suite
make help           # list every target
```

- **On Linux**, run `make linux-gui` once before `make run`. It adds Qt, which pywebview needs to open a window.
- **The models are downloaded when you first unlock a study**, and they take more than a gigabyte (see [models.md](models.md) for details).
- **A checkout and an installed app share one [data folder](design.md#where-the-app-keeps-its-files)**, and with it the models. Set `ALUMENANS_DATA` to give a checkout a folder of its own.

### Trying out the app

To try the app you need a recording. The test corpus has some public recordings (currently three, all in Russian; more are coming soon).

```bash
make corpus-pull    # needs gcloud, signed in with any Google account
```

The recordings are downloaded into `tests/corpus/public/`, one in each folder. (It is also possible to download manually without `gcloud`, but we don't list the direct links here since they can become stale; you can figure them out from the `Makefile`).

In the app, create a study in a folder outside the checkout, with Russian as its language, and add the recording with "Add a recording from another folder…".

## Testing

### The test suite

```bash
make test                                  # everything
make test T=tests.test_proofreading        # one module; a class or a single test is named in the same way
```

The tests need no models and no network. Two things about them are easy to miss:

- **The frontend has tests too.** They are in `tests/page/` and run under Node's own test runner, with nothing to install. `make test` runs them, and skips them silently on a machine without Node. Install Node before you change the frontend.
- **Some tests read the source code and do not run it.** They catch what would otherwise show up only in a build or on another user's machine:
  - a third-party import that is not pinned in `pyproject.toml`;
  - a string of the user interface that is missing from one of the catalogs;
  - a letter outside ASCII in code that must work for every recording language;
  - a call from the frontend to an operation that does not exist.

### Checks outside the suite

Some checks are too slow for the suite, or need a window or real recordings. Run the one that fits your change:

| After a change to | Run | What it does |
|---|---|---|
| How the frontend and the backend talk: an operation, its reply, or the code that calls it | `make walk` | Drives the real frontend in a hidden window: it unlocks a temporary study, opens an interview, edits it and searches it. Add a step when your change adds a path. |
| Transcription | `make corpus A="transcribe"` | Transcribes the recordings of the corpus again and shows what changed in the turns. It is slow, and it needs the speech models and the recordings. |
| The proofreading flags, the detectors of personal data, or grouping | `make corpus A="run"` | Runs these three stages on the corpus and compares each output with the accepted one. It needs no recordings. [tests/corpus/README.md](../tests/corpus/README.md) explains the corpus. |
| The dependencies or the build scripts | `make self-test` | Runs [the self-test](design.md#the-self-test) in the checkout. CI runs it on both builds. |
| A workflow in `.github/workflows/` | `make zizmor` | Checks the workflows for security faults, as CI does. |

A new detector, or a change to a threshold or to the rules that turn claims into findings, needs numbers from the corpus. `make corpus A="detectors"` and `make corpus A="flags"` measure them.

### Trying a build

CI builds the Windows installer and the macOS app for every pull request, so there is rarely a reason to build one yourself. Both builds are attached to the CI run as artifacts and stay there for one day. If you do need to build one, the scripts are in `packaging/`.

## Finding your way around

```
src/alumenans/        the app: the backend, and the frontend in resources/page/
tests/                the test suite; page/ holds the frontend's tests, corpus/ the test recordings
tools/                scripts for developers: the corpus, the walk, the module graph, the version
packaging/            the Windows installer and the macOS app
infra/                the team's infrastructure in Google Cloud, as Terraform
docs/                 documentation
.github/workflows/    CI and the release
```

### Module graph

`make modules` generates a graph of every module of the package and the imports between them, and opens it in the browser. Click a module to read what it is for and what it imports; drag modules to rearrange them.

## Conventions

- **Everything is in English except what a user reads.** Names, comments, docstrings and the output of developer tools are in English, with American spelling. Other languages appear in two places: the catalogs of the interface language, and the language packs with their tests. [Language packs](design.md#language-packs) explains both.
- **Text of the user interface is never a literal.** In Python it is `t("key")`, with the strings in `src/alumenans/locales/`. In the frontend it is `tr("key")` or a `data-i18n` attribute, with the strings in `resources/page/i18n.js`. Add a new key to every language.
- **A docstring describes its own module, class or function**, and not the code that uses it.
- **Diagnostics go through `logging`.** An installed app has no console, so whatever is printed is lost.

## Common changes

### Adding or upgrading a dependency

Add new dependencies sparingly: every package makes the builds larger, and a package with native code must have wheels for both platforms that we ship. If you do add one:

1. Pin its exact version in `pyproject.toml`, run `uv lock`, and commit `uv.lock` with it. `make install` and both builds stop if the two files disagree.
2. List it in `THIRD-PARTY-NOTICES.md`. If the package ships no license file, the builds fail until you add its license text to `packaging/license-texts/` and to `OVERRIDES` in `packaging/third_party_licenses.py`.
3. After an upgrade of onnxruntime or numpy, check which macOS their wheels need. `MACOS_MIN` in `packaging/macos/build-mac.py` and `LSMinimumSystemVersion` in `packaging/macos/Info.plist` must both name it.

### Other changes

Each of these has rules that the linked section explains:

- A new recording language: [Language packs](design.md#language-packs).
- A new model: [models.md](models.md#adding-a-model).
- A new or modified operation: [Operations](design.md#operations).
- A change to the stored format: [Schema versions and migrations](design.md#schema-versions-and-migrations).

## Pull requests

To propose a change, fork the repository and open a pull request against `main`.

- **The title** starts with a type and a colon, then a capitalized summary: `feat: Assign speakers to words`. The types are `feat` (new behavior for the user), `fix`, `refactor` (the same behavior with different code), `chore`, `ci`, `docs` and `test`. When a pull request mixes types, use the prevalent one. Pull requests are squash-merged, so the title becomes the commit on `main`.
- **CI runs on every pull request.** For your first pull request, it starts only after a maintainer has approved the run. [Continuous integration](design.md#continuous-integration) says what it runs.
- **To be merged**, a pull request needs the check "CI passed", one approving review, and every review thread resolved. A change under `.github/` or `packaging/` needs the review of a code owner.

## For the team

These need access that only the team has:

- **The Windows test machine.** The team has a Windows machine in the cloud for trying a build over remote desktop. [infra/README.md](../infra/README.md) explains how to use it.
- **The private recordings.** `make corpus-pull` also gets the private cases of the corpus when your gcloud account can read their bucket. [tests/corpus/README.md](../tests/corpus/README.md) explains how they are kept.
- **Releases.** [Releases](design.md#releases) says how to start one.
