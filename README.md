# ALumenans

ALumenans is a free, entirely offline tool that takes a sensitive interview
from recording to a transcript that is safe to share, all on the
researcher's own laptop.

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
  <img src="docs/img/pipeline.svg" width="760" alt="An interview recording goes through Silero VAD, then GigaAM v3 and 3D-Speaker ERes2Net, to a transcript with speaker turns. The researcher proofreads it. Natasha and GLiNER suggest personal data, the researcher decides each replacement, and the result is an anonymized transcript plus an encrypted anonymization key.">
</p>

A chain of small, specialized models finds the speech, transcribes it,
tells the speakers apart and detects personal data. Between the models sit
two steps that belong to the researcher: proofreading the transcript and
deciding what to anonymize.

## What working with it looks like

**Proofreading.** The app marks the places where the speech model was
unsure. The researcher steps through them one by one, replays the audio
for each and fixes the text. A misheard ordinary word only hurts the
quality of the transcript, but a misheard name can slip past anonymization,
so this step comes first.

![The proofreading tab: a transcript with an uncertain word highlighted, and a panel for correcting it](docs/screenshots/proofreading.jpg)

**Anonymization.** The app highlights the names, organizations, places,
contacts and dates it found. The researcher decides what happens to each:
replace it with a pseudonym, keep it, or hide it. Pseudonyms are inflected
to fit the sentence.

![The anonymization tab: a transcript with pseudonyms in place of names, the list of findings and the anonymization key](docs/screenshots/anonymization.jpg)

**Export.** Once everything the app found is decided, the anonymized
interview is saved as plain text, under a name typed for export: the name
an interview is worked on under is often the respondent's. The original
can then be deleted from the study. Saving the anonymization key (the
mapping from each pseudonym back to what it replaced) is not built yet.

## Status

ALumenans works today for Russian-language recordings, with the interface
in Russian or English. It runs on Windows and on macOS 14+ (Apple Silicon).

Next on the roadmap:

- an independent security audit, with the report published;
- a personal-data detector fine-tuned on spoken interviews, to cut false
  positives;
- anonymization rules that research communities define and share
  themselves;
- more recording languages, starting with Kazakh.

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
