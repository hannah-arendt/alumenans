# ALumenans

ALumenans is a free, entirely offline tool that takes a sensitive interview
from recording to a transcript that is safe to share, all on the
researcher's own laptop.

<!-- Uncomment when version 1.0.0 is published: the two addresses work only from that release on.
<p align="center">
  <a href="https://github.com/hannah-arendt/alumenans/releases/latest/download/ALumenans-Setup.exe"><img src="docs/img/download-windows.svg" height="64" alt="Download for Windows"></a>
  &nbsp;&nbsp;
  <a href="https://github.com/hannah-arendt/alumenans/releases/latest/download/ALumenans-mac.zip"><img src="docs/img/download-mac.svg" height="64" alt="Download for Mac"></a>
</p>
-->

<p align="center">
  <a href="docs/guide/en.md#install">How to install</a> · <a href="docs/guide/en.md">User guide</a>
  <!-- Uncomment when the Russian guide exists: · <a href="docs/guide/ru.md">Руководство на русском</a> -->
</p>

<p align="center">
  <img src="docs/img/hero.png" width="760" alt="The anonymization tab of ALumenans. In the transcript, names and places are replaced with pseudonyms. Beside it is the key: the list of everything that was found, with the decision that the researcher made about each.">
</p>

It was built by and for social researchers and human-rights defenders who
interview people at risk: people who speak about persecution, torture and
activism under authoritarian rule. For them a leaked recording or a name
left in a transcript can put the respondent in danger.

## Why ALumenans

- **Private.** Recordings and transcripts never leave the laptop. The only
  network use is the one-time download of the models, when a study in a
  language is opened for the first time. Every
  file the app keeps of a study is encrypted on disk, under the study's
  password.
- **Small.** Five small open models do the work, and all of them run on an
  ordinary laptop CPU. There is no subscription, no GPU and no company in
  the loop.
- **The researcher decides.** We don't expect small models to produce a
  perfect transcript or to anonymize it on their own. The whole tool is
  designed to make their output easy to inspect and correct: the models
  propose, and the researcher approves every replacement.
- **Errors you can see.** Generative speech models such as Whisper can
  invent a fluent sentence that nobody said. Our transcriber has a simpler
  architecture: it can mishear a word, but the result looks wrong, and the
  app highlights the words it was unsure about.
- **Made for spoken Russian.** Off-the-shelf detectors of personal data are
  trained on written text and struggle with spontaneous speech, and Russian
  grammar makes replacement harder: a pseudonym has to take the case of the
  word it replaces. ALumenans handles both.

## How it works

<p align="center">
  <img src="docs/img/pipeline.svg" width="760" alt="An interview recording goes through a model that finds where the speech is (Silero VAD). One model turns the speech into words (GigaAM v3) while another tells the voices apart (3D-Speaker ERes2Net), which gives a transcript with speaker turns. The researcher proofreads it. Two models suggest personal data (Natasha and GLiNER), the researcher decides each replacement, and the result is an anonymized transcript plus an encrypted anonymization key.">
</p>

A chain of small, specialized models finds the speech, transcribes it,
tells the speakers apart and detects personal data. Between the models sit
two steps that belong to the researcher: proofreading the transcript and
deciding what to anonymize. The diagram names the models that work on
Russian recordings; [docs/models.md](docs/models.md) lists the models of
every language.

## Using ALumenans

The [user guide](docs/guide/en.md) explains how to install the app and
walks through the work on one interview: transcribing the recording,
proofreading the transcript, anonymizing it and exporting the result. It
also says what the app protects and what it leaves to the researcher.

## Credits

ALumenans is developed and maintained by [Arendt Labs](https://arendtlabs.org).

The public repository was created with a fresh Git history, so earlier contributions are not reflected in the commit log.
We would like to acknowledge the following people for their contributions to ALumenans before its public release:

- Julia Kuzevanova ([@nelepelniza](https://github.com/nelepelniza)) conceived ALumenans, designed its user experience, and developed its original implementation.
She introduced the tool to research and human-rights organizations, grew its initial user community,
and served as its sole maintainer until the project expanded to a larger team.
- Inna Amogolonova ([@innaamogolonova](https://github.com/innaamogolonova)) conducted a thorough review of the codebase and prepared it for public release.
- Aleksandar Milicevic ([@aleksandarmilicevic](https://github.com/aleksandarmilicevic)) set up the build and CI infrastructure,
reorganized the codebase, added English localization, and implemented encryption for intermediate data.

## Development

- [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) says how to set up a checkout and send a pull request.
- [docs/design.md](docs/design.md) explains how the app is built, and why.
- [docs/models.md](docs/models.md) lists the models that the app uses.

## License

ALumenans is licensed under the [GNU GPL, version 3 or later](LICENSE).
The source code is public at https://github.com/hannah-arendt/alumenans.
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) lists the bundled
components and their licenses, and every build includes the full text of
each license.
