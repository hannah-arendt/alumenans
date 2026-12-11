# Test corpus

Real recordings that the pipeline is run on, stage by stage. `tools/corpus.py`
does the work; `tests/test_corpus.py` runs the same checks as tests and skips
them on a machine that has no recordings.

- `private/` is ignored by git. Recordings that must not be published go here.
- `public/` is committed. It is empty until there are recordings that can be shared.

Another folder of cases can be added with the `ALUMENANS_CORPUS` environment
variable.

## One case

```
private/my-interview/
  case.toml                  what the recording is (written by `new`)
  recording.m4a              the recording
  notes.txt                  optional: the researcher's notes
  cache/transcript.json      machine transcript (written by `transcribe`)
  reference.txt              the transcript as a person hears it, personal data marked
  expected/<stage>.json      accepted output of each stage (written by `accept`)
  expected/baseline.json     accepted quality numbers (written by `accept`)
  out/<stage>.json           current output, for looking at a diff (ignored by git)
```

Three roles: a person provides `case.toml`, the recording and
`reference.txt`; the machine produces `cache/` and `expected/`, which are
committed for a public case; `out/` is scratch.

## Adding a recording

```
make corpus A="new my-interview"         # creates private/my-interview/case.toml
#   copy the recording into the folder, set its name and the speaker count in case.toml
make corpus A="transcribe my-interview"  # slow: speech recognition, once
make corpus A="accept my-interview"      # records the current output as the starting point
make corpus A="draft my-interview"       # writes a first reference.txt to correct
```

The models are taken from this checkout's models folder (`src/models/`).
`python -m alumenans.models ru` puts the models of a language there: it moves
what an earlier version of the program downloaded and downloads the rest.
`--models DIR` or `ALUMENANS_MODELS` names another models folder, such as an
installed copy's.

## Sharing private cases

`private/` is in no repository, so people who work on the same private cases
need another way to pass them around. One is a Google Cloud Storage bucket
that only they can read:

```
export ALUMENANS_CORPUS_BUCKET=gs://my-bucket   # in the shell profile; no trailing slash
make corpus-pull                                # the bucket's cases into private/
make corpus-push                                # the cases of private/ into the bucket
```

Both need `gcloud`, signed in to an account that may use the bucket. `push`
copies the folders that have a `case.toml`, without `out/`, and the files
directly in `private/`, such as a README; any other folder stays on the
machine. Neither command deletes anything. Of two copies of a file the newer
one stays, so pull before changing a reference and push after.

## The reference

`reference.txt` is what the quality numbers are measured against, so a person
has to make it. `draft` writes a starting point: the machine transcript, one
line per turn, with the personal data the program found already marked.

```
[00:04.0] Спикер 2: Меня зовут {{person:Мария Иванова}}, я живу в {{place:Казани}}.
[00:12.0] Спикер 1: Вы знакомы с {{person:Нютой Федермессер}}?
[00:16.5]
```

A new case is a draft: `case.toml` says `draft = true`. A draft is left
out of the tests, and a command that is given no case name skips it (`run`,
`accept`, `sources` and the others), so its numbers are never taken for
measurements. Name the case to work on it. Delete the line when the
reference is checked.

Correct it while listening to the recording:

- **Words.** Write what was said, including what the program missed.
- **Speakers.** Fix the number after «Спикер» where the voice is someone else's.
  If two people speak within one line, split it into two lines; an approximate
  timecode for the new line is enough.
- **Personal data.** Every name, place, organisation, contact, age or date of
  birth goes in `{{category:fragment}}`, whether or not you would mask it.
  Categories: `person`, `org`, `place`, `contact`, `age`, `birth`, `other`.
  Add marks the program missed, delete marks that are wrong, fix wrong categories.
  The mark says what the fragment is. Whether to mask it is the researcher's
  decision in each study and is not recorded here: the program is judged on
  finding and classifying, not on guessing that decision.
- The last line is a lone timecode: where the recording ends.

Because the draft starts from the machine's own words, the error rate measured
against it comes out a little too low: an error nobody noticed stays in the
reference.

### Correcting it in the app

The app is the easier place to listen and correct. Open the recording there
(the same file as in the case folder), proofread it, and in the anonymization
tab accept every real finding with the right category, mark what the program
missed, and dismiss the false findings. Masking is not needed: an entity that
is left visible is marked just the same. A finding that is neither accepted
nor dismissed is not a mark. Then:

```
make corpus A="reference my-interview --study /path/to/study-folder"
```

It asks for the study password, reads the interview file that the app keeps in
the study folder, and writes `reference.txt` from it, replacing the one that
was there.

## Checking

```
make corpus A=run        # what changed since the accepted output, with a diff
make corpus A=metrics    # the quality numbers, next to the baseline
make corpus A=flags      # how well the proofreading flags point at the wrong words
make corpus A=sources    # what each source of the personal-data search adds, and its filter
make corpus A=accept     # the current output and numbers become the accepted ones
make test T=tests.test_corpus
```

A changed stage output is not necessarily a regression. It says the output is
different: read the diff, and accept it if the change is intended. The quality
numbers are the judge: the test fails when one of them is worse than the
baseline by more than the margin (`margin` in `case.toml`, 0.01 by default).

`sources` prints Markdown tables and lists to read
(`tools/corpus_sources.py`). It names cases by number, in the order of
`list`, so that a report can be kept without the names of private cases; the
lists still quote the recordings. It keeps what each source returned
in the case's `out/` folder, so only the first run is slow.

The `flag_quality` stage is a measurement kept as a snapshot. A word of the
transcript is wrong when the reference has another word in its place, or none
(fillers are compared in one spelling). The stage counts the flags that are on
a wrong word and the wrong words that have a flag, and counts the words and
the wrong words by the speech model's confidence. A change in the flags then
shows in the diff as a change in these counts. No test judges them: more flags
on wrong words and fewer flags elsewhere pull against each other, and which
is worth more is for a person to say.

## What is not covered yet

Half of anonymization (contacts and identification numbers, grouping, pseudonyms,
the replacement itself) runs in the page's JavaScript, which these tests cannot
call. The `detection` stage and the detection numbers cover the Python half only.
