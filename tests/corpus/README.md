# Test corpus

Real recordings that the pipeline is run on, stage by stage. `tools/corpus.py`
does the work; `tests/test_corpus.py` runs the same check as tests and skips
it on a machine that has no cases.

- `public/` is committed, all but the recordings.
- `private/` is ignored by git. Cases that must not be published go here.

## One case

```
public/my-interview/
  case.toml                   the recording's file name, language, number of speakers
  recording.m4a               the recording (never in git: see "Where a case is kept")
  reference.txt               the transcript as a person hears it, personal data marked
  expected/transcript.json    the accepted machine transcript
  expected/table.bin          the table of the speech model that the transcript was read from
  expected/proofreading.json  the accepted proofreading flags on that transcript
  expected/detection.json     the accepted findings of personal data in the reference's words
  expected/grouping.json      the accepted groups of the reference's marks
  out/<stage>.json            an output that differs from the accepted one (ignored by git)
```

A person provides `case.toml`, the recording and `reference.txt`. The program
has four stages, each with one input:

| Stage | Reads | Runs on |
|---|---|---|
| `transcript` | the recording | `transcribe` only: it is slow and needs the speech models |
| `proofreading` | `expected/transcript.json` and `expected/table.bin` | `run`, the tests |
| `detection` | `reference.txt`, without its marks | `run`, the tests |
| `grouping` | `reference.txt`, with its marks but not their numbers | `run`, the tests |

The search for personal data reads the reference and not the machine
transcript, because in the app anonymization comes after proofreading.
Grouping reads the reference's marks and not what the search found, so that
it is judged on its own: it is given every mark as a finding, as when a
person opens the anonymization key and has decided nothing yet.

The transcriber returns the table of the speech model together with the
transcript. The suggestions of the proofreading flags are read from that
table, so it is kept beside the transcript and accepted with it. It is a
binary file, and it is not compared: two tables that give the same
transcript count as the same output.

`expected/` holds the output of each stage that a person accepted. An output
that differs from it waits in `out/` until it is accepted or the code is
changed back; an empty `out/` means nothing waits. That is the only check
there is: the output of a stage is the accepted one.

## The numbers

The numbers say how far an output is from the reference. They are computed
when they are asked for and kept nowhere.

| Number | Of the stage | Says |
|---|---|---|
| `wer` | `transcript` | the share of the reference's words the transcript got wrong |
| `speaker_repairs` | `transcript` | the changes of speaker that a person has to repair: those of the reference that the transcript lacks or has at another word, and those that only the transcript has |
| `speaker_wrong_words` | `transcript` | the words that the transcript gives to another speaker than the reference does |
| `flag_precision` | `proofreading` | the share of the flags that are on a word the reference corrects |
| `flag_recall` | `proofreading` | the share of the words the reference corrects that have a flag |
| `detection_recall` | `detection` | the share of the reference's marks that were found |
| `detection_precision` | `detection` | the share of the findings that are on a mark |
| `category_accuracy` | `detection` | of the marks that were found, the share with the right category |
| `grouping_precision` | `grouping` | of the pairs of marks the program put in one group, the share that name one thing |
| `grouping_recall` | `grouping` | of the pairs of marks that name one thing, the share the program put in one group |

No test judges them. A number moves only when an output or the reference
does; a changed output is shown with the numbers that moved, before and
after, and accepting it is the decision that the new numbers are fine.

## Commands

```
make corpus A=list                        # the cases and what each one has
make corpus A="new my-interview"          # creates private/my-interview/case.toml (--public for the other part)
make corpus A="transcribe my-interview"   # slow: speech recognition; shows what changed in the turns
make corpus A=run                         # proofreading, detection and grouping: what changed, with a diff and the numbers
make corpus A=accept                      # what waits in out/ becomes the accepted output
make corpus A=metrics                     # the numbers of the accepted output
make corpus A=flags                       # the flags and the speech model's confidence against the wrong words
make corpus A=detectors                   # what each detector of the personal-data search adds
make test T=tests.test_corpus
```

A command that is given no case name takes every case. `accept` runs
nothing: it moves the files that `transcribe` and `run` left in `out/`, so
what is accepted is what was looked at. After a new transcript is accepted,
run again: the flags are made on the accepted transcript.

The models are taken from the app's data folder, which a checkout shares
with an installed copy. `python -m alumenans.models ru` gets the models of
a language if they are not there yet.

`detectors` prints Markdown tables and lists to read
(`tools/corpus_detectors.py`), for the cases of each language apart, with
the detectors of that language's pack. It names cases by number, in the
order of `list`; the lists still quote the recordings. It keeps what each
detector returned in the case's `out/` folder, so only the first run is
slow, until the detectors' code changes.

## Adding a recording

```
make corpus A="new my-interview"
#   copy the recording into the folder, set its name and the speaker count in case.toml
make corpus A="transcribe my-interview"
make corpus A="accept my-interview"
make corpus A="run my-interview"          # proofreading: all that can run before there is a reference
make corpus A="accept my-interview"
make corpus A="draft my-interview"        # writes reference.draft.txt
#   correct the draft and rename it to reference.txt
make corpus A="run my-interview"
make corpus A="accept my-interview"
```

A stage that can run and has nothing accepted fails the test, on purpose:
a case whose accepted output was never made, or never committed, would
otherwise go unmeasured without anyone noticing. A stage that cannot run
yet (no accepted transcript, no `reference.txt`) is skipped.

## The reference

`reference.txt` is what the numbers are measured against, so a person has to
make it. `draft` writes a starting point, `reference.draft.txt`: the accepted
machine transcript, one line per turn, with the personal data the program
found already marked. Nothing reads a draft. When it is checked, rename it to
`reference.txt`.

```
[00:04.0] Собеседник 2: Меня зовут {{Мария Иванова|person#1}}, я живу в {{Казани|place:city#2}}.
[00:12.0] Собеседник 1: {{Маша|person#1}}, вы знакомы с {{Нютой Федермессер|person#3}}?
[00:16.5]
```

Correct it while listening to the recording:

- **Words.** Write what was said, including what the program missed.
- **Speakers.** Fix the number after «Собеседник» where the voice is someone else's.
  If two people speak within one line, split it into two lines; an approximate
  timecode for the new line is enough.
- **Personal data.** Every name, place, organisation, contact, age or date of
  birth goes in `{{fragment|category}}`, whether or not you would mask it.
  Categories: `person`, `org`, `place`, `contact`, `age`, `birth`, `other`.
  A place may say its kind, `{{Казани|place:city}}`; the numbers are measured
  on the category alone. An adjective made from a place is a mention of it
  (`{{московском|place:city}}`); the name of a language is not.
  Add marks the program missed, delete marks that are wrong, fix wrong categories.
  The mark says what the fragment is. Whether to mask it is the researcher's
  decision in each study and is not recorded here: the program is judged on
  finding and classifying, not on guessing that decision.
- **What a mark names.** A number at the end, `{{Маша|person#1}}`,
  says which person, place or other thing the fragment names: marks with the
  same number name the same one. The numbers themselves mean nothing. A draft
  has none; a mark without a number takes no part in the grouping numbers.
- The last line is a lone timecode: where the recording ends.

Because the draft starts from the machine's own words and findings, the
numbers measured against it come out a little too good: an error nobody
noticed stays in the reference.

### Correcting it in the app

The app is the easier place to listen and correct. Open the recording there
(the same file as in the case folder), proofread it, and in the anonymization
tab accept every real finding with the right category, mark what the program
missed, and dismiss the false findings. Masking is not needed: an entity that
is left visible is marked just the same. A finding that is neither accepted
nor dismissed is not a mark. Check the anonymization key as well: each group there becomes
a number in the reference, so every occurrence of a group must name the same
thing, and no two groups the same one. Then:

```
make corpus A="reference my-interview --study /path/to/study-folder"
```

It asks for the study password, reads the interview file that the app keeps in
the study folder, and writes `reference.txt` from it, replacing the one that
was there.

## Where a case is kept

Recordings are never in git: they are too big. Everything else of a public
case is committed.

| Part | `case.toml`, `reference.txt`, `expected/` | The recording |
|---|---|---|
| `public/` | git | a bucket that anyone can read; its address is in the `Makefile` |
| `private/` | a bucket that only the people who work on these cases can read | the same bucket |

```
make corpus-pull    # the buckets' files into the folders
make corpus-push    # the folders' files into the buckets
make corpus-status  # which files a push or a pull would copy, and what to run
```

All three need `gcloud`. For the public part, `pull` gets the recordings,
which is needed only to transcribe again, and `push` sends the recordings and
needs the right to write to that bucket.

The commands do the private part too if `gcloud` can read the private
bucket, whose address is in the `Makefile`. If it cannot, they say that they
skip the private cases. `push` copies the private folders that have a
`case.toml`, without `out/`, and the files directly in `private/`, such as a
README; any other folder stays on the machine. No command deletes anything.
Of two copies of a file the newer one stays, so pull before changing a
reference and push after.

A private case is in no repository, so a change that was not pushed exists on
one machine only. The commands of `tools/corpus.py` that change a private
case end with a reminder to push, and `make corpus-status` lists the files
that a push or a pull would copy.
