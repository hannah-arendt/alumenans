# The design of ALumenans

This guide explains how ALumenans is built. It assumes that you know what the app does (see the [README](../README.md)) and that you can read Python and JavaScript.

For a map of the source code modules and their dependencies, generate the [module graph](CONTRIBUTING.md#module-graph).

## Architecture

### A pywebview app

ALumenans is a desktop app with a user interface written in HTML, CSS and JavaScript, and everything else written in Python. The library that joins the two is [pywebview](https://pywebview.flowrl.com/).

pywebview opens an ordinary desktop [window](#window) and fills it with a [**web engine**](#web-engine): the part of a browser that displays pages and runs JavaScript, without the tabs, the address bar or the menus. The engine is not shipped with the app. pywebview uses the one that the operating system already has:

| Platform | Web engine |
|---|---|
| Windows | WebView2 (the engine of Microsoft Edge) |
| macOS | WebKit (the engine of Safari) |
| Linux | Qt WebEngine |

So the app has two halves:

- The [**frontend**](#frontend) is the code that runs inside the web engine. It implements the user interface and lives in `src/alumenans/resources/page/`.
- The [**backend**](#backend) is a Python process. It does all the work: it reads and writes the study's files, runs the speech and language models, and remembers what the user is doing. It is the rest of `src/alumenans/`.

<p align="center">
  <img src="img/architecture.svg" width="880" alt="The window contains a web engine, which runs the frontend. The backend contains the server, the bridge, and the session with its operations. The frontend calls operations over the bridge and sends HTTP requests to the server. The backend starts two jobs, each a child process: the transcriber and the downloader. It talks to each in JSON Lines. Everything runs on the user's computer except one internet connection, from the downloader to Hugging Face.">
</p>

### How the frontend and the backend talk

A pywebview app has two ways to connect its halves, and ALumenans uses both on purpose.

The main one is the [**bridge**](#bridge). pywebview takes a Python object and makes its methods callable from JavaScript: for example, a line in the frontend like `await app.interview_merge(revision, turn)` asks the backend to run a Python function and returns its result. Each function that can be called this way is an [**operation**](#operation). Opening a study, starting a transcription, editing the transcript, searching for personal data and saving the anonymized text are all operations.

The bridge is the default for two reasons:

- **It is simple.** A call is a function call. There are no routes to write, and arguments and results are converted to and from JSON automatically.
- **It is private.** The bridge exists only inside the window. No other program on the computer can reach it, so the text of an interview never passes through a network socket, not even a local one.

Unfortunately, not everything can go over the bridge. A web engine fetches some things by URL and offers no other way to supply them. For those the backend runs a [**server**](#server): an ordinary HTTP server that listens on the local address 127.0.0.1. It is used for three things:

- **The frontend's own files.** The window loads `index.html` from the server, and then the scripts and the style sheet. Loading them straight from disk does not work: the scripts are JavaScript modules that import one another, and a web engine refuses such imports between local files.
- **The audio of the recording.** The player in the proofreading tab is an `<audio>` element, and it needs a URL. To jump to the middle of a two-hour recording it asks the server for a range of bytes instead of the whole file.
- **Error reports.** When the frontend's own JavaScript fails, it posts the error to the server, which writes it to the log. This goes over HTTP so that it still works when the bridge is the thing that is broken.

In ALumenans, all communication between the frontend and the backend follow two **design principles**:

- **The backend never calls the frontend.** For things that change without a user action, such as the progress of a transcription, the frontend polls while the transcription is running.
- **The backend holds the state.** The frontend keeps no record of its own about which study is unlocked or which interview is open. Every reply that changes this tells the frontend where the [session](#session) is now, and the frontend draws what it was told.

### Who may talk to the server

A server on 127.0.0.1 can be reached by every program on the computer, and by a malicious website open in the user's browser. The server therefore answers only the app's own window:

- When the backend starts, it makes a random **secret**. It gives the secret to the window as part of the window's URL, which is passed inside the process and never sent over a network connection.
- The frontend sends the secret back with every request. The server refuses a request for audio, or an error report, that does not carry it.
- The frontend's own files are served without the secret. They are the same for everyone and contain nothing private.
- Every request must also be addressed to exactly `127.0.0.1` and the server's port. This blocks a trick (DNS rebinding) by which a website can make a browser treat a local server as part of that website.

### What happens at startup

1. The user starts the app, which runs `python -m alumenans` (`__main__.py`, then `main` in `app.py`).
2. The backend creates the session and starts the server on a free port, in a background thread.
3. The backend opens the window and gives it the server's URL with the secret.
4. The web engine loads `index.html` and the scripts from the server. From then on the frontend calls operations over the bridge.

## The session and its operations

The [architecture](#architecture) section said that the frontend calls [operations](#operation) and that the backend holds the state. This section looks inside that part of the backend:

<p align="center">
  <img src="img/model.svg" width="880" alt="The frontend calls the operations and receives replies as dictionaries. The operations read the state of the session, ask the handles to do the work, and translate between the backend's types and the frontend's dictionaries. Only the operations build dictionaries for the frontend; everything below them takes and returns types. The current state of the session holds the handles: OpenStudy, the unlocked study, and OpenInterview, the open interview. The handles take and return immutable data: Study, Recording, Interview and Update.">
</p>

- **The [session](#session)** (`session.py`) records where the user is in the app. It is a state machine.
- **A [handle](#handle)** (`study/`) owns an open file of the study. The current state of the session holds the handles that exist at that moment.
- **An [operation](#operation)** (`operations/`) is a function that the frontend calls. It reads the state, asks the handles to do the work, and builds the reply.
- **Immutable data** is what the handles take and return: a `Study`, a `Recording`, an `Interview`. These types are described in later sections.

### The session is a state machine

The [**session**](#session) records where the user is in the app. It is a state machine with seven [**states**](#state):

<p align="center">
  <img src="img/states.svg" width="880" alt="The session starts in NoStudy. Choosing a folder leads to Locked. The right password leads to Preparing, where models are downloaded. When the models are ready the session is Unlocked; if the download fails it is Locked again. From Unlocked, opening an existing interview leads to Open, and choosing a recording leads to Chosen. From Chosen, starting a transcription leads to Transcribing. When the transcript is ready the session is Open; if the transcription is stopped or fails it is Chosen again.">
</p>

| State | The user has | Fields |
|---|---|---|
| `NoStudy` | not chosen a study folder | none |
| `Locked` | chosen a folder, but not entered its password | `folder` |
| `Preparing` | entered the right password; the models for the study's language are being downloaded | `study`, `job` |
| `Unlocked` | an unlocked study, and sees its list of interviews | `study` |
| `Chosen` | chosen a recording that has no transcript yet | `study`, `recording` |
| `Transcribing` | started the transcription of that recording | `study`, `recording`, `job` |
| `Open` | an interview open for proofreading and anonymization | `study`, `interview`, `recording` |

The diagram shows the main path. Two things are left out to keep it readable:

- From any of the three states at rest, the user can open another interview, choose another recording, or go back to `Locked` by choosing another folder.
- An interview that already has a transcript can be transcribed again. That leads to `Transcribing` from any state at rest, and back to `Unlocked` if it is stopped or fails.

Each state is a class of its own, an immutable dataclass, and its fields are exactly the things that exist in that state:

```python
@dataclass(frozen=True)
class Open:
    study: OpenStudy
    interview: OpenInterview
    recording: Recording | None
```

This is the reason for the design. The alternative is one object with optional fields (`study`, `interview`, `recording`, each possibly `None`), and code that must check them before every use. Here, a function that receives an `Open` knows that there is an interview, and no state can have an interview without an unlocked study.

The current state is the backend's only record of where the user is. Something new that the backend must remember goes into a state, not into a global variable or an attribute of some other object.

### Handles

The `study` and the `interview` in a state are mutable [**handles**](#handle). A handle owns an open encrypted file and a lock that protects it:

- **`OpenStudy`** is an unlocked study: its folder, the key to its files, and the open study file.
- **`OpenInterview`** is the interview that the user is working on: the open interview file and the undo history.

The session closes a handle when it enters a state that does not hold it. Nothing else closes a study or an interview.

`OpenInterview` holds the current value of `Interview`; each user action replaces it with a new one, saves it to the interview file, and keeps the old one for undo (see [steps and undo](#steps-and-undo)). `OpenStudy`, on the other hand, does not cache the content of the study folder, and instead reads it from disk every time it is needed (its method `look()` reads the folder and returns a `Study`).

### Operations

An operation is a Python function that is marked with a decorator. This is a complete one, which records the tab of the interview that the user is on:

```python
@operation(Open)
def interview_set_stage(state: Open, stage: str):
    state.interview.set_stage(Tab(stage))
    return {}
```

- **`@operation(Open)`** lists the states in which the operation may run. In any other state the session refuses the call and tells the user why (for example, "Choose a recording first").
- **The first parameter** is the current state. Because of the decorator, it is certain to be an `Open`.
- **The other parameters** are the arguments that the frontend passed. They arrive as JSON and are converted to the annotated types by the session, so every parameter must be annotated with a type.
- **The return value** is the reply: a dict that is sent back to the frontend as JSON. This operation has nothing to say, so the dict is empty.

An operation can also ask for objects from the backend by declaring keyword-only parameters with fixed names: `window` (to open a file dialog) and `session` (see [jobs](#jobs) below).

An operation that may change the state is a [**transition**](#transition). It is marked with `@transition` and returns a `Moved` with the new state:

```python
@transition(NoStudy, Locked, Preparing, Unlocked, Chosen, Open)
def study_open(state: State, folder: str = "", *, window):
    if not folder:
        folder = window.ask("folder")
        if folder is None:
            return {"cancelled": True}
    ...
    return Moved(Locked(chosen), {"cancelled": False})
```

The frontend calls an operation by its name, through one object, `app`, in `client.js`:

```js
const reply = await app.interview_merge(revision, turn.id);
```

Nothing else is needed to add an operation: `api.py` gives pywebview an object with one method for every decorated function. A test (`tests/test_page.py`) reads every `app.<name>(` call in the frontend and checks that the operation exists and takes that many arguments.

One rule holds across the whole backend: **only `operations/` builds a dictionary for the frontend.** The handles, and everything they use, take and return types.

Editing the interview shows how this works. After each step, the frontend must be told what to redraw: which turns changed, what the groups of personal data are now, and whether there is a step to undo. `OpenInterview` does not build that reply. Each of its methods that makes a step returns an `Update`:

```python
@dataclass(frozen=True)
class Update:
    # The interview before and after the step.
    before: Interview
    after: Interview

    # The undo history after the step: the tabs in which the step that undo
    # would take back, and the step that redo would make again, were made.
    undo_tab: Tab | None
    redo_tab: Tab | None

    # The groups of personal data after the step, and the key of the group
    # that the step made or changed.
    groups: tuple[Group, ...] | None
    changed_group: str | None
```

The function `report` in `operations/interview_view.py` translates an `Update` into the reply. It compares `before` with `after` and sends only the turns that differ. All operations that update the interview use the `@update` decorator, which is syntactic sugar for `@operation(Open)` plus translating the `Update` and exceptions they can throw (`StaleRevision`, `EditError`) into a reply dictionary.

```python
@update
def interview_merge(state: Open, revision: int, turn_id: int) -> Update:
    return state.interview.merge(revision, turn_id)
```

### What happens during a call

Here's a worked example for when the frontend wants to merge two turns in a transcript (in response to a user action):

1. The frontend calls `app.interview_merge(3, 7)`.
2. pywebview runs the method of the same name in the backend, on a new thread. The method calls `Session.call`.
3. The session checks that the operation may run in the current state. If not, it replies with a refusal.
4. The session converts the arguments to the annotated types and runs the operation.
5. If the operation returned a `Moved`, the session enters the new state. Anything that the old state had open and the new state does not have, such as an interview file, is closed.
6. If the operation raised an exception, the session turns it into a reply (see the table below).
7. In the frontend, `app` returns the reply if it succeeded, and throws an `AppError` otherwise.

Every reply has an `ok` field. A reply that is not ok also has a `kind`, which tells the frontend what to do about it:

| `kind` | Whose fault | Example | What the frontend does |
|---|---|---|---|
| `refused` | User's | The chosen file is already the recording of another interview. | Shows the reply's message to the user. |
| `wrong_password` | User's | | Asks for the password again. |
| `stale` | Nobody's | The frontend sent an edit to revision 5 of the interview, but the backend already has revision 6. | Cancel the edit and sync the state. |
| `failed` | A bug in the app | An operation raised an exception that nobody expected. | Shows that something went wrong. The backend logs the traceback. |

Code at any level of the backend raises a `UserError` (`errors.py`), or a subclass of it, when something that the user asked for cannot be done. Its message is written for the user, and its `kind` becomes the kind of the reply: `refused`, unless the subclass says otherwise. Every other exception is a bug in the app and becomes `failed`.

### Concurrency

pywebview runs every call from the frontend on a new thread, so two operations can run at the same time. The session has one lock, and only transitions take it: a transition holds the lock from the moment the session reads the state until the state is replaced. This is acceptable because transitions are short. The two things that take long, downloading models and transcribing, do not run inside a transition (see [jobs](#jobs) below). The slowest transitions are opening and decrypting an interview file, and checking a password. There is one exception: a transition that opens a system dialog, to choose a folder or a file, holds the lock for as long as the dialog is open. The dialog is modal, so the user cannot start anything else in the meantime.

Operations that do not change the state run without the lock. To maintain a consistent view of the study files, both handles (the study handle and the interview handle) have their own, separate locks that protect all file operations. For example, `study_view` is a plain operation, and `OpenStudy` ensures that its look at the study's folder does not run concurrently with the deletion of one of its files.

### Jobs

Two things take long and end on their own: downloading models and transcribing a recording. Each one is a [**job**](#job): work that the backend starts in a child process when it is needed.

- The [**transcriber**](#transcriber) turns one recording into text. It loads the speech models, sends the finished transcript back to the backend, and exits. Running it as a separate process means that the memory the speech models use is returned to the system before the models for finding personal data are loaded.
- The [**downloader**](#downloader) fetches the [models](models.md) for a study's language the first time a study in that language is opened. Doing this in a separate process also helps the security argument: the downloader is the only process that connects to the internet, and it knows nothing about the study: its only argument is the code of a language, and it never receives the key or the path of a file. The backend holds the key and the decrypted interviews, and it never opens an internet connection. So no process can both read a study and reach the internet.

A job reports its progress and its result on its standard output, in [JSON Lines](https://jsonlines.org/): one JSON object per line.

The session state owns the job: `Preparing` holds the downloader and `Transcribing` holds the transcriber. A job is therefore stopped in the same way as an interview file is closed: the session leaves the state that holds it. This happens when the user presses the stop button, and also when the user closes the window.

An operation cannot wait for a job to end, so jobs work like this:

1. The transition returns `Moved(Transcribing(...), then=start)`. The session enters the new state, then calls `start`, which starts the job. The operation replies at once.
2. When the job ends, a thread of the job calls `session.move(before, make)`. This changes the state to the one that `make` returns, but only if the session is still in the state `before`. If the user has meanwhile gone somewhere else, nothing happens.
3. The frontend learns of the change by polling. While a job is running, it calls the `progress` operation on a timer. The reply reports the progress, and includes the new description of the session if the state has changed since the frontend last saw it.

## The interview

This section describes the data model of one [**interview**](#interview), which is a transcript together with the user's annotations of it. All of it lives in `document/`. That package contains only immutable data and pure functions that work on that data; it reads no files.

### The transcript

A [**transcript**](#transcript) is a sequence of [**turns**](#turn), in the order of their starting timestamp. A turn is a run of [**words**](#word) that one speaker says. A word is a run of non-space characters, so punctuation is part of the word: `Hello,` is one word.

A word carries what the speech model said about it:

```python
@dataclass(frozen=True)
class Word:
    id: WordId
    text: str
    # When the word is heard, in seconds.
    start: float
    end: float
    # How sure the speech model was of the text. It is dropped when the
    # user retypes the word.
    confidence: float | None
    # Who last changed the letters, and the words of the speech model's
    # transcript that this word comes from.
    author: Author
    origin: tuple[WordId, ...]
```

Three properties of the transcript matter to the rest of the backend:

- **Identifiers are stable.** Every word and every turn has an identifier. The transcript issues identifiers from a counter and never reuses one, so an identifier always means the same word. Identifiers say nothing about order: after an edit, a turn can hold the words 41, 42, 47, 48, 44.
- **A transcript is immutable.** An edit makes a new transcript, and the turns that the edit did not touch are the same objects in both. This makes it cheap to keep earlier versions (see [steps and undo](#steps-and-undo)) and to find what an edit changed: `changed_turns` compares turns by identity.
- **Everything points at the text through spans.** A [**span**](#span) is a run of adjacent words of one turn, written as the identifiers of its first and its last word: `(47, 48)`. A mention of an entity, a dismissal, a proofreading flag and a finding of personal data are each attached to a span.

The interview file also keeps the original copy of the transcript exactly as the transcriber returned it.

<p align="center">
  <img src="img/interview.svg" width="880" alt="A turn is drawn twice, as a row of words with their identifiers: before and after an edit. Before the edit the words are I (41), called (42), Annapetrova (43), from (44), Tver (45) and yestreday. (46). The interview stores a mention on the span (43, 43) of entity 1. The app computes flags on words 43 and 46 and a finding of a place on word 45. The user retypes the turn, and the edit returns a new transcript and Replaced = {43: (47, 48)}. After the edit, Anna (47) and Petrova (48) are new words in place of word 43, and yesterday. was retyped and is still word 46. The mention has followed its words to the span (47, 48). The flags were computed again and are gone; the finding on word 45 is still there.">
</p>

### Editing the transcript

`editing.py` has four [**edits**](#edit). Each is a function that takes a transcript and returns a new one:

| Edit | What it does |
|---|---|
| `retext` | Changes the turn's words so that they add up to a given text.  |
| `split_turn` | Cuts a turn in two. |
| `merge_turns` | Joins a turn with the next one, provided both are by the same speaker. |
| `set_speaker` | Assigns a turn to another speaker. |

Any change of a turn's text (free typing, accepting a suggestion) goes through `retext`; frontend simply sends the entire new text of the turn, and the backend then aligns the turn's old words with the new text and replaces only the runs of words that differ. What happens to each run depends on how many words there are:

- **A run of n words became n different words.** The words keep their identifiers and their times. A word whose letters changed loses the speech model's confidence and alternatives.
- **A run of n words becomes a different number of words.** The old words are gone. The new words get new identifiers and share the time of the words that they replace.

The second case removes words that spans may point at. So every edit also returns a dictionary, `Replaced`, which maps each word that no longer exists to the words that took its place. The exact rules, including how the time is divided, are in the docstring of `editing.py`.

### Annotations

An `Interview` is the transcript and the user's [**annotations**](#annotation) of it. An annotation is something that the user said about the interview, and the interview file stores it. There are four kinds:

- **Speaker names** and **topic marks** on turns (denoting a turn that starts a new topic).
- **Entities and their mentions.** An entity is something that the text names and that may be personal data: a person, an organization, a place. It has a category and the user's decision about it: masked under a pseudonym, or left visible. A mention says that the words of a span name an entity.
- **Dismissals** are recorded when the app generated a hint (see below) and the user dismissed it.

Everything that the user can do to an interview is a pure function in `interview.py` that takes an interview and returns a new one: `add_entity`, `dismiss`, `set_topic` and so on.

**Annotations follow their words.** A mention and a dismissal are attached to spans, and an edit can replace the words of a span. `interview.py` is responsible for updating all the spans inside the interview's annotations: whenever the transcript is edited, it passes the new transcript and `Replaced` to `follow`, which moves every annotation's span to where its words are now. In the figure, the mention on word 43 becomes a mention on words 47 and 48. An annotation disappears when all of its words are deleted, and a split of a turn inside a span cuts the annotation in two. A dismissal also disappears when its words are reworded, because it was about the old wording. A mention stays, because a corrected name still names the same person.

A new kind of annotation therefore needs three things: a rule in `follow` for what an edit does to it, a check in `validate`, and a migration of the interview file.

### Hints

A [**hint**](#hint) is something that the app found in the text and points out to the user. There are two kinds: a proofreading **flag** on a word that may be wrong, and a **finding** of personal data.

**The interview stores annotations and never hints.** Hints are computed from the transcript. The same holds for information derived from the hints, such as the groups in the groups in the anonymization tab (which are essentially entity suggestions before the user approves them) and default pseudonyms.

When an interview is shown to the user, annotations "override" the hints on the same span. For example, if the same span has both a flag and a flag dismissal, the flag is not shown; when the same span has both a finding and a mention, then findings is considered resolved.

This has two consequences:

- **No hint is ever out of date.** After an edit the flags are computed again from the new transcript. `OpenInterview` keeps the findings of the last search in memory, together with the transcript that was searched, and uses them only while that transcript is the current one.
- **A better detector needs no migration.** A change to a detector or to a threshold applies to every interview, including those that were made before the change.

Both kinds of hint are computed in the same way. Several sources look at the text, and each returns `Evidence`: a span, the name of the source and a score. Then one policy function, which holds every threshold, decides which spans become flags or findings. Proofreading is in `proofreading.py`, and the search for personal data is in `anonymization/`. The sections on [proofreading](#proofreading) and [anonymization](#anonymization) describe each of them.

### Steps and undo

A [**step**](#step) is one change to the open interview: an edit of the text, or a change to the annotations. Every method of `OpenInterview` that makes a step does the same four things:

1. It compares the [**revision**](#revision) that the frontend sent with the revision of the current interview. If they differ, the frontend was showing an older interview, and the method raises `StaleRevision`.
2. It applies the pure function for the step to the current interview. If the function returns the same object, the step changed nothing, and the method stops here.
3. It gives the new interview the next revision number and saves it. The interview file is brought from the old interview to the new one: only the turns and the kinds of annotation that differ are rewritten.
4. It puts the old interview on the undo stack and empties the redo stack.

The undo history is two stacks of whole interviews stored in memory in `OpenInterview`. Keeping whole interviews is cheap, because an interview shares with the one before it every turn that the step did not change. Three things follow from this design:

- **One history serves both tabs.** Proofreading and anonymization work on the same `Interview`, so their steps form one sequence. Each entry records the tab in which its step was made, and every `Update` names the tab of the step that undo would take back next. The frontend uses this so that nothing is undone where the user does not see it: when the next step was made in the other tab, the first press of undo only goes to that tab (`undoIn` in `transcript.js`).
- **The history lasts as long as the interview is open.** It is kept in memory only. The interview file holds the current interview and nothing earlier.
- **A function that changes nothing must return the object that it was given.** This holds for every edit and every function in `interview.py`. Step 2 relies on it, and so does everything that compares turns by identity.

## Language packs

ALumenans has two independent language settings. The **interface language** is the language of the buttons and the messages. The user chooses it, and its strings are in catalogs (`locales/` for the backend, `i18n.js` for the frontend). The **recording language** is the language in which the interviews of a study are spoken. This section is about the recording language.

A [**language pack**](#language-pack) is everything that the backend needs that is language-dependent. It is a subpackage of `languages/` named by the language code, such as `languages/ru/`, and it builds one object of the class `Language`:

```python
@dataclass(frozen=True, eq=False)
class Language:
    # The code by which a study file names its language: "ru".
    code: str
    # Letters that are compared as one: in Russian, "ё" counts as "е".
    same_letters: Mapping[str, str]
    # Sounds that are not words, such as "um".
    fillers: frozenset[str]
    # The words of the language and their base forms.
    dictionary: Dictionary | None
    # Lists of words and names that the dictionary lacks.
    vocabularies: tuple[Vocabulary, ...]
    # The detectors that find personal data in a text.
    detectors: tuple[Detector, ...]
    # Puts a pseudonym into the grammatical form of the words that it replaces.
    in_form_of: Callable[[str, str, int, int], str] | None
    # The model that turns speech into words.
    speech: Speech | None
    # What a masked name is replaced with, for each category: "Person", "City".
    default_pseudonyms: Mapping[str, str]
```

The transcriber uses `speech`. [Proofreading](#proofreading) uses the dictionary, the fillers and the vocabularies. [Anonymization](#anonymization) uses the detectors, `in_form_of` and the default pseudonyms. The next three sections explain each of these.

Four rules hold for language packs:

- **A study has one recording language.** The user chooses it when they create the study. The study file and every interview file store its code, and `OpenStudy` holds the `Language` of the unlocked study.
- **Only a pack knows its language.** Everything outside the packs and the interface catalogs must work for any language. A function that needs to know something about the language takes a `Language` as an argument, and there is no global "current language". `text.py` holds the few things that are true of every language, such as what a word is and how two words are compared.
- **A capability can be missing.** A pack sets a field to `None` when it cannot provide it, and the code that uses the field must handle that. Without a dictionary, proofreading does not flag unknown words. Without `in_form_of`, a pseudonym is written as it is.
- **Anything written into the user's documents follows the recording language.** Pseudonyms and speaker labels come from the pack, whatever the interface language is. Messages to the user follow the interface language.

Adding a language means adding a pack. `languages.codes()` lists the packs, and the frontend offers them when the user creates a study. `tests/test_languages.py` holds the contract that every pack must keep. There are two packs today: Russian, and a first sketch of English that has no dictionary and no `in_form_of`.

## Transcription

Transcription turns the files of a recording into the [turns](#turn) of a transcript. It runs in the [transcriber](#transcriber), which is a [job](#jobs), and its code is in `transcription/`. It has three stages:

1. `audio` decodes the files into samples.
2. `recognition` runs the speech model on the samples, which gives a [probability table](#probability-table) for the recording, and `decoding` reads the words from that table.
3. `diarization` assigns a speaker to every word.

Once all the stages are done, the transcriber joins the words into turns and sends its result to the backend as one message: the duration of the recording, the turns, each with its speaker and its words, and the probability table. The backend makes the [transcript](#the-transcript) from the turns (`from_machine_turns`), and words and turns get their identifiers there. It stores the table in the interview file, because [proofreading](#flags) reads it later.

A developer can run the transcriber without the window. With `--output` it writes the result to a file:

```bash
python -m alumenans.transcription.worker --language ru transcribe recording.m4a --speakers 2 --output result.json
```

We will now look at the transcription stages in more detail.

<p align="center">
  <img src="img/transcription.svg" width="880" alt="A time axis runs from 0 to 60 seconds, with five rows under it and the name of a step between every two rows. Chunks: four chunks of 20 seconds that begin 16 seconds apart, so that two neighbors share 4 seconds; the fourth goes on past the minute. Step: the speech model. Probability tables, one per chunk: under every chunk, a strip of frames, and in every frame a few cells that are dark where the model gives a piece a high probability. In every overlap, the end of the earlier table and the start of the later table are drawn faint: the table of the recording does not take them. Step: stitching. Probability table of the recording: one strip for the whole minute, with a mark inside every overlap where it passes from the table of one chunk to the table of the next. Step: decoding. Words: a row of short bars over the whole minute. Step: diarization. Turns: the same words in four runs, each in the color of its speaker and with the speaker's name under it: speaker 1 until 7 seconds, speaker 2 until 40 seconds, speaker 1 until 47 seconds, then speaker 2. The turns pay no attention to where the chunks begin and end.">
</p>

### Audio

**The recording is decoded into memory.** ffmpeg converts every file into the one format that the models take (mono, 16,000 samples per second) and writes the samples into a pipe. The decoded sound is never written to a file: it would be the interview unencrypted, and a transcriber that is stopped would leave it behind.

**A recording can have several files**, when an interview was interrupted. The files are decoded one after another into one array of samples and transcribed as one conversation, so that "Speaker 1" is the same person in all of them. Every time in a transcript is counted in seconds from the start of the first file.

**The silence at the two ends of a recording is left out.** A voice activity detector finds where the first speech begins and where the last speech ends, and the speech model is given only what lies between.

### Recognition

The speech model is the one that the study's [language pack](#language-packs) names (`Language.speech`). It does not return text. It reads a stretch of audio and returns a [**probability table**](#probability-table): for every *frame* of the audio (a frame is 40 ms for the Russian model), a probability for each *piece* of text that may be written there. A piece is a letter, a few letters, a punctuation mark, or the *blank*, which stands for "nothing new here". A model with this kind of output is called a CTC model.

Two pieces of work remain:

- **Chunking and stitching.** The model cannot read a whole recording at once. So the recording is cut into chunks, and the tables that the model returns for the chunks are put together into one table for the recording.
- **Decoding.** The words have to be read from that table.

onnx-asr, the library that runs the model, can do both, but neither works well on our corpus, so we do both ourselves. The next two sections say why. This has two costs:

- **We use private functions of onnx-asr.** The library computes the table and has no public function that returns it. Check those calls in `recognition` when the version of the library changes.
- **It works only for CTC models.** A language pack can therefore currently name only a CTC model as its speech model.

#### Chunking and stitching

`recognition` cuts the recording into [**chunks**](#chunk) of 20 seconds with 4 seconds of overlap (`plan_chunks`).

**Why not cut at pauses?** It seems better to cut where nobody speaks, so that no word is cut in two, and onnx-asr's own chunking does that. It is worse, for two reasons:

- **Short chunks.** Spontaneous speech has a lot of pauses. A cut at every pause, which is what the library makes, gives very short chunks. They do not give the model enough context, and it makes twice as many errors on our data.
- **Sentences that are not there.** The model treats the start of its input as the start of a sentence and the end of its input as the end of one, so the first word of a chunk tends to get a capital and the last word a full stop. People pause in the middle of a sentence all the time. In our experiments, 28% of the first words after a cut at a pause had the wrong case and 21% of the words before one had the wrong punctuation mark, against 2% and 3% elsewhere.

**Why an overlap of 4 seconds?** Wherever the cut is, the model writes unreliably near the edges of its input: the words for about 1 second, and capitals and punctuation for about 2 seconds. With an overlap of 4 seconds, every moment of the recording is at least 2 seconds inside some chunk. The overlap costs about 20% more recognition time.

**Stitching** makes the probability table of the recording from the tables of the chunks, and `joining.py` does it. For the frames of an overlap, we take frames from the earlier chunk up to some point and from the later chunk after it. Because the model can time emitted pieces slightly differently, we need to align the two chunks first. We do this using a variant of [Dynamic Time Warping](https://en.wikipedia.org/wiki/Dynamic_time_warping): two frames match if their probabilities are alike, and a blank frame may be left out at no cost.

**Why not stitch the words?** The alternative is to decode every chunk first and then to look for a word that both chunks wrote. In our experiments it gives the same words. But it ties chunking to decoding. Stitching the tables uses nothing but the tables: no words and nothing of the language. And decoding gets one table and never learns where the chunks were. So **the probability table of the recording is the boundary between the two**, and each side can change without the other. The [interview file](#what-the-files-hold) keeps that table.

#### Decoding the model's output

[**Decoding**](#decoding) is reading the words from the probability table, and `decoding.py` does it.

The simple way is greedy: take the most probable piece of every frame, merge every run of frames that hold the same piece, and drop the blanks. A blank between two frames of the same piece keeps them apart, and that is how a double letter is written. onnx-asr's decoder works this way. It goes wrong in two ways.

**The most probable path does not write the most probable text.** A *path* is one choice of a piece for every frame, and the *sequence* of pieces that it writes is what is left after the merging. Many paths write the same sequence, and the probability of a sequence is the sum over all of them. Say someone draws out the vowel of "no", and the model gives this to the three frames after the `n`:

| Frame | 1 | 2 | 3 |
|---|---|---|---|
| `o` | 0.6 | 0.45 | 0.6 |
| blank | 0.4 | 0.55 | 0.4 |

The greedy path is `o`, blank, `o`, which writes "noo". It is the only path that writes two letters, and its probability is 0.6 × 0.55 × 0.6 ≈ 0.20. Six paths write one `o` (`o o o`, `o o _`, `_ o o`, `o _ _`, `_ o _`, `_ _ o`), and together they have 0.71. So "no" is more than three times as probable as "noo", but the greedy decoder writes "noo".

**The most probable sequence does not say the most probable word.** The model also writes capitals and punctuation, and it is often surer of the word than of those. Say it gives these probabilities to five sequences:

| `Will` | `Well,` | `well,` | `Well` | `well` |
|---|---|---|---|---|
| 0.30 | 0.25 | 0.20 | 0.15 | 0.10 |

The most probable sequence is `Will`. But four of the five sequences say "well", with 0.70 between them. We call what a sequence says, whatever its case and its punctuation marks, its [**wording**](#wording).

**So the text that we want is the most probable wording, written as its most probable sequence:** `Well,` in the example. We find both with a beam search (`_search`). It goes through the frames in order and carries the 24 most probable candidates from frame to frame, each with the total probability of all the paths that lead to it. A first search has wordings as its candidates. A second search, which follows only the sequences that say the chosen wording, finds the sequence to write.

**The same search gives the alternatives for proofreading.** Run over the frames of one word, the search for wordings returns what else the model considered there, each with its probability relative to the wording that was written. We call these the [**alternatives**](#alternative) of the word, and [proofreading](#flags) suggests them. The backend computes them from the interview's probability table when proofreading asks for them (`OpenInterview.other_wordings`). This is the main reason for storing the probability table in the interview file.

For every word, decoding returns its text, its time and a confidence. A word starts at the frame of its first piece and lasts until the next word starts.

### Speakers

The user provides the number `K` of people speaking in the recording, and `diarization` assigns every word to one of those `K` speakers.

First, it uses a voice model to map every word of the audio to a *voice embedding*: a vector that is close to the embeddings of other words said in the same voice. To that end, it calls the voice model on a one-second stretch of audio around the beginning of the word. It uses the beginning because the time of a word includes the pause after it.

Now that we have an embedding for every word, we need to cluster those embeddings into `K` speakers. The simplest way is a standard clustering algorithm, but that has the wrong bias: it asks "Which speaker does this word belong to?" independently for every word, while in fact people speak in continuous stretches. A better question is "How do we cut this transcript into turns and assign a speaker to every turn?" so that 1) the embeddings of the words in all turns of the same speaker are close together, and 2) there are not too many turns, especially not turns that begin in the middle of a sentence.

Formally, we look for a speaker for every word and a *centroid* for every speaker (a vector in the embedding space) that maximize this objective:

- *(fit)* the sum, over all words, of the cosine similarity between the embedding of the word and the centroid of its speaker,
- *(continuity)* minus the total cost of all speaker changes.

A change costs less after the end of a sentence (based on punctuation inserted by the speech model), and more inside a sentence.

Without the continuity term, this is the objective of [k-means clustering](https://en.wikipedia.org/wiki/K-means_clustering); with it, the algorithm is called [segmental k-means](https://doi.org/10.1109/29.60082). `assign_speakers` implements this algorithm. Like k-means, it starts from an initial guess of the centroids and alternates two steps until nothing changes:

1. **Assignment.** Given the centroids, find the speakers of the words that maximize the objective. In k-means, every word would go to the nearest centroid. Here the continuity term makes neighboring words depend on each other, so `viterbi_path` finds the best sequence of speakers by dynamic programming.
2. **Update.** Given the speakers of the words, the centroid of every speaker becomes the average embedding of that speaker's words.

Neither step lowers the objective, so the algorithm converges, but like k-means only to a local maximum that depends on the initial guess. So we run it from 20 initial guesses and keep the result with the highest objective. The guesses are chosen deterministically, so that a recording always gets the same transcript.

**Why not a library?** sherpa-onnx, which runs our voice model, offers two ready-made solutions, and we measured both on our test corpus:

- **Its speaker diarization** (`OfflineSpeakerDiarization`) finds the turns with a separate segmentation model and then clusters them. It needs one more model, takes several times as long, and gave nearly a whole recording to one speaker in two of our seven dialogues.
- It also provides a simple **embeddings clustering** algorithm, but that one does not take the continuity objective into account.

A turn is a run of words with one speaker, and the transcriber joins the words into turns (`turns_of` in `worker.py`). The user can later manually break up monologues into multiple turns, but transcription never does so automatically. As a consequence, a recording with one speaker is one turn, and no voice model is loaded for it.

Transcription changes the text that decoding wrote in two places, both in `worker.py`. The most probable sequence sometimes has a run of punctuation marks after a word, such as two full stops after a word that is cut off, or a comma twice. `one_mark` writes such a run as one mark: `well..` becomes `well...`, and `no,,` becomes `no,`. And the speech model sometimes writes a dash where it hears a new utterance begin. `turns_of` drops such a dash, because the turn already says who speaks.

## Proofreading

Proofreading starts from the text produced by the speech model, which the user then edits. During proofreading, the backend computes [**flags**](#flag), which are the proofreading kind of [hint](#hints), and the user can react to them (dismiss or accept a suggestion). The code is in `lexicon.py` and `proofreading.py`.

### The lexicon

The [**lexicon**](#lexicon) is everything that the app takes to be a word of the study's language. It answers one question, `Lexicon.knows(word)`, and it draws on three things:

- The **dictionary** knows the ordinary words of the language in all their inflected forms.
- The **fillers** are sounds such as "um" that the speech model writes down and that are not words.
- The **vocabularies** hold custom lists of words and names that the dictionary lacks.

A [**vocabulary**](#vocabulary) is a list of entries:

```python
@dataclass(frozen=True, slots=True)
class Entry:
    # The ways to write it, the usual one first.
    spellings: tuple[str, ...]
    # The category of personal data that it names. None if it is not
    # known whether the entry is personal data.
    category: str | None = None

@dataclass(frozen=True, slots=True)
class Vocabulary:
    entries: tuple[Entry, ...] = ()
```

An entry is written once, in its base form, and covers the word in all its forms. Its category matters only to [anonymization](#detectors); the lexicon treats every entry as a word.

Vocabularies come from two places today:

- **A language pack can ship vocabularies.** They are text files inside the pack, and `read_vocabulary` parses them.
- **Every study has its own vocabulary.** It holds the words that the user asked the study to remember during proofreading. The study file stores it, and its entries currently have no category; loading study vocabularies from files is coming soon.

A study lexicon (class `Lexicon`) represent the set of words a study knows and includes the dictionary and all the vocabularies (the study's own and any vocabularies that ship with its langyage).

**Words are compared by their base forms.** A word in speech is rarely in the form in which a vocabulary lists it: the vocabulary has "leaf" and the speaker says "leaves". So the lexicon compares the base forms of the two words, which `lexicon.base_forms` gets from the dictionary.

A written form can belong to more than one word: "leaves" is a form of "leaf" and also a form of "leave". The lexicon does not guess which one the speaker meant. `base_forms` returns every base form that the word may have, and two words match when they have one in common. So "leaves" matches the entry "leaf", and it also matches the entry "leave".

A name often consists of several words, and for that there are two more functions. `lexicon.reading` returns the base forms of each word of a wording, in order. `lexicon.agree` takes two readings and says whether they match word by word, so "green leaves" agrees with "green leaf". [Anonymization](#anonymization) uses these two to find the names of a vocabulary in the text and to decide that two names are one.

In a language without a dictionary, a word has no base form but itself, so it matches only the same word.

### Flags

Flags are computed in two stages (see the [hints](#hints) section):

1. **Sources** look at one turn and return an `Evidence` object that points to a span of words and says how sure the source is that the words are wrong. There are two sources today. One reports the doubt of the speech model about each word, and the other reports each word that the lexicon does not know.
2. **The policy** is one function, `flags`. It takes all the evidence and decides which spans get a flag, with what score, and whether the flag suggests another wording. A span gets at most one flag. A flag is itself an `Evidence`, and its field `because` lists the evidence that it rests on (so evidence in principle can stack, although today there are only two levels).

**Every decision is in the policy.** A source never decides anything, and every threshold is a constant next to `flags`. So a change to how proofreading behaves is a change to one function, and a new signal is a new source.

The current policy is that any word not in the lexicon gets a flag (and its score depends on the model's doubt). Suggestions are drawn from the [alternatives](#alternative) of the word that are made of words of the lexicon, and the five most probable of those are shown.

### What the user does with a flag

- **The user corrects the word**, by typing or by accepting the suggestion. Both are [edits](#editing-the-transcript), and the flags are computed again from the new transcript.
- **The user dismisses the flag**, which says that the word is right as it is. The interview stores this as a dismissal (see [annotations](#annotations)), and the policy gives no flag to a dismissed span.
- **The user asks the study to remember the word.** The word goes into the study's vocabulary, so it is in the lexicon from then on, in every interview of the study.

## Anonymization

Anonymization replaces the personal data in a transcript with pseudonyms. The app's job is to detect likely occurrences of personal data in the text and propose them to the user; the user then decides whether and how to mask them.

The way from the transcript to the anonymized text has five stages:

1. **Detectors** read the text of each turn and report what looks like personal data.
2. **The policy** turns these reports into findings, which are the personal-data kind of [hint](#hints).
3. **Grouping** puts together the occurrences of one name, so that the user decides about "Anna Petrova" once and not at every point where she is named.
4. **The user decides** about each group: mask it under a pseudonym, leave it visible, or say that it is not personal data. The interview stores the decisions as entities, mentions and dismissals.
5. **Masking** writes the anonymized text, in which the mentions of every masked entity are replaced with its pseudonym.

### Categories

Every piece of personal data has a [**category**](#category), which says what kind of thing it is: a person, an organization, a place, a contact and so on. A category is a plain string. It may carry a kind after a colon, as in `place:city`, and `base` returns the category without its kind. The current list is in `anonymization/__init__.py`.

The category decides three things: the default pseudonym ("Person 1", "City 2"), where the anonymization tab shows a group, and which occurrences can be grouped together, because only occurrences of the same base category can name one entity.

**A category is an open string.** Nothing validates a category when it is stored, and a stored interview may hold one that the current code does not list. Code that reads a category must therefore treat one that it does not know as the category `other`.

### Detectors

A [**detector**](#detector) finds personal data in the text of one turn:

```python
@dataclass(frozen=True)
class Detector:
    # The name that its claims carry.
    name: str
    # Takes the text of a turn. Returns the pieces that look like personal
    # data, each with its category and a score.
    read: Callable[[str], list[Found]]
    # The models that it needs, and the function that loads them.
    models: tuple[Model, ...] = ()
    load: Callable[[], object] | None = None
    # The least score at which an answer of the detector counts.
    threshold: float = 0.0
```

A detector is deliberately simple. It sees plain text, so it knows nothing about words, turns, annotations or other detectors. For each piece that it reports, it gives a category and a score from 0 to 1 that says how sure it is (a detector with no notion of confidence scores everything at 1). A score below 0 speaks **against**: it says that the piece is not of that category.

Each language pack lists its own detectors in `Language.detectors`. `anonymization/detectors.py` has building blocks that do not depend on the language, and a pack combines them with detectors of its own. For example, the Russian pack currently uses these:

| Detector | What it is |
|---|---|
| `contact`, `russian_contact` | Regular expressions for data that has a fixed form, such as e-mail addresses and phone numbers. |
| `natasha` | A library for named-entity recognition in Russian. |
| `vocabulary` | Finds the names of the pack's vocabularies that have a category. |
| `gliner` | A multilingual model that is asked with prompts such as "city or town". The pack maps each prompt to a category. |
| `part_of_speech` | Only speaks against: a word that the dictionary reads as a pronoun, a particle, a verb or another part of speech that a name cannot be is not a person or a place. |
| `filler` | Only speaks against: a filler sound of the language is not personal data of any category. |

A detector that needs a model names it in `models`, so that the [downloader](#jobs) fetches it together with the other models of the language. The models are loaded before the first search of a process. If one of them does not load, the search fails with a `DetectorsError`, and the user sees its message.

### From claims to findings

`findings.claims` runs the detectors of the language over every turn and lays their answers over the words. Each answer that reaches the threshold of its detector becomes a [**claim**](#claim): an `Evidence` with a span, a category, the name of the detector and the score.

One function, `findings.findings`, is the policy. It turns the claims into [**findings**](#finding) and guarantees that no word has more than one finding. As in proofreading, the detectors never decide anything, and a change to how the search behaves is a change to this function.

The current policy works as follows. Claims on the same span form one candidate, in the category that has the highest total score, where a claim that speaks against subtracts from the total. Of two candidates that share a word, the longer one wins. A wording that is a finding in one turn is a finding wherever the same words occur.

A finding is **open** until the user has decided about its words. `open_findings` drops every finding whose words are all covered by a mention or by a dismissal. This is the rule from the section on [hints](#hints): an annotation overrides the hints on the same span.

### Occurrences and groups

The user does not decide about findings one at a time. A long interview might name the same person dozens of times, variably by full or first name, in different grammatical forms. So the anonymization tab shows [**groups**](#group), and a decision about a group covers everything in it.

<p align="center">
  <img src="img/groups.svg" width="880" alt="Two turns are drawn as rows of words with their identifiers. Speaker 1 says: Anna (1) Petrova, (2) you (3) grew (4) up (5) in (6) Tver? (7). The second turn is by speaker 2, whom the user named Anna: Yes, (8) Tver (9) is (10) my (11) home. (12). The app computes three findings: a person on the span (1, 2), a city on word 7 and a city on word 9. The interview stores a mention on the span (1, 2) of entity 1, and the name of speaker 2. The anonymization tab shows two groups. The first belongs to entity 1, a person who is masked as Person 1. Its occurrences are Anna Petrova, which is fixed because it is a mention, and Anna, the name of speaker 2, which is free and shown as new. The second group has no entity yet; it is a city and would be masked as City 1. Its occurrences, Tver? and Tver, are both free, because they are open findings.">
</p>

An [**occurrence**](#occurrence) is one point in the interview where something is named. There are three kinds:

- **A mention**, which is an annotation: the user has said that these words name this entity.
- **An open finding**: the search found these words, and the user has not decided about them yet.
- **The name of a speaker.** When the user gives a speaker a real name, that name stands before each of the speaker's turns, so it has to be masked like any other name.

An occurrence is **fixed** when the user has put it in an entity, and **free** otherwise. In the figure, "Anna Petrova," is fixed, and the other three occurrences are free.

A group is either an entity with all of its occurrences, or a set of free occurrences that has not yet been assigned to an entity. The second kind is a suggestion: it becomes an entity when the user first decides something about it.

**Groups are computed and never stored.** `groups.groups` computes them from the interview and the open findings each time they are shown. Fixed occurrences stay in the entity where the user put them. Free occurrences are placed by how they read:

- **Two occurrences read alike** when they have the same base category and their wordings [agree](#the-lexicon). The name of a person, an organization or a place can also be given in part, so two such occurrences read alike when one of them is a single word of the other, as "Anna" is of "Anna Petrova".
- **A free occurrence joins an entity** that has an occurrence which reads like it. If several entities qualify, it joins the one that was named nearest before it in the text, or else the first one after it. In the figure, the name of speaker 2 joins entity 1 in this way.
- **The remaining free occurrences are grouped among themselves** by the same rule. In the figure, the two findings of "Tver" form such a group.

The grouping can be wrong: with two Annas in one conversation, a lone "Anna" may land with the wrong one. The user then moves the occurrence out of its group. The interview stores this as one more annotation, an `Apart`, which keeps the occurrence out of that entity from then on.

### What the user does to a group

Each command of the anonymization tab is a function in `groups.py` that takes the interview and the findings and returns a new interview:

| Command | What it does |
|---|---|
| `mask` | Masks the group, under a pseudonym that the user typed or under the default one. |
| `leave_visible` | Leaves the group in the text as it is. |
| `take_in` | Fixes the free occurrences of a group in its entity. |
| `set_category`, `rename` | Change the category of the group, or the name under which the tab lists it. |
| `join` | Makes one group of two. |
| `move_out`, `move_occurrence` | Move one occurrence out of its group, or into another group. |
| `dismiss` | Says that the words are not personal data. |
| `mark` | Marks words that the search missed. |

Every command is a [step](#steps-and-undo), so it is saved at once and can be undone. Four rules hold for all of them:

- **Selecting a group saves nothing, but any change to a group saves it.** A group without an entity exists only as a computation. The first command that changes it creates the entity and fixes in it every occurrence that the group shows.
- **A group that is saved for the first time is masked.** This holds for every command except `leave_visible`: a group that the user renames, joins with another one or moves to another category is masked from then on.
- **New occurrences wait for the user.** After an edit or a new search, a saved group can show free occurrences that read like it. They are shown as new and are not masked until the user takes them in.
- **Words that no detector found cannot be free.** A free occurrence exists only because a finding does. So when the user marks words by hand, `mark` fixes them at once: in the entity of that category that they read like, or else in a new one. It does the same for every other occurrence of the same words.

### Pseudonyms and masking

A masked entity has a [**pseudonym**](#pseudonym). It is either the one that the user typed, or a default one: the label that the language pack gives for the category, followed by a number, as in "Person 2". The numbers are counted through the groups in the order of the text. A label in brackets, such as "[contact removed]", is used as it is.

**Only a typed pseudonym is stored.** The default pseudonyms are computed together with the groups, so their numbers always follow the order of the text and may change when a group is added earlier in it.

`masking.py` computes what the anonymized text contains:

- `replacements` returns, for each mention of a masked entity, the text that replaces its words. The pseudonym is put into the grammatical form of those words if the language pack has `in_form_of`, and the punctuation around the words is kept.
- `speaker_label` returns what stands before the turns of a speaker: the pseudonym if the speaker's name belongs to a masked entity, the name itself if it does not, and a numbered label if the user gave the speaker no name.
- `text` returns the whole anonymized interview as plain text.

### The anonymization key and export

The list of groups, each with its decision and its pseudonym, is the [**anonymization key**](#anonymization-key): the mapping between the real names and the pseudonyms. The term comes from data protection, where the key must be kept apart from the pseudonymized data. In the app, the key is the panel of the anonymization tab that lists the groups. The app does not save the key to a file yet.

The export tab saves the anonymized text. Two checks protect the user:

- **A text with undecided occurrences is not exported.** While any occurrence is free, such a text could still contain a real name, so `OpenInterview.anonymized_text` raises `OpenFindings` and the operation refuses.
- **The name of the file must not give anybody away.** The saved file carries the interview's name for export and never its working name, which may be the name of the respondent. The app generates an export name such as "Interview 3", and `masking.given_away` warns when a name that the user typed contains a word that the interview masks.

## Storage

The backend keeps a study in encrypted SQLite files in the study folder: one [**study file**](#study-file) and one [**interview file**](#interview-file) for each interview. The package `storage/` reads and writes them. Two rules hold for the package:

- **A storage module knows one file.** Nothing in `storage/` reads a folder or decides where a file goes. That is the job of `study/`, and `study/` is the only package of the app that imports `storage/`.
- **A store takes and returns types.** An (interview or study) [**store**](#store) is an open file, with one method for each thing that is read or written: `InterviewStore.save(interview, previous)`, `StudyStore.words()`. No SQL and no connection leave the package.

### What the files hold

| File | Contents |
|---|---|
| Study file | The study's title, the language of its recordings, its vocabulary, and a record of each interview that was deleted after its anonymized text had been saved. |
| Interview file | The paths to its recording files. The original transcript the transcriber returned, which is never changed, and the [probability table](#probability-table) that it was read from. The interview as it is now: its turns and annotations. The interview's name, the tab that it was left on, and what of it was exported. |

Recording paths are stored in one of two ways. A file in the study folder, or under it, is stored by its relative path from that folder, so that the folder can be moved together with its recordings. Any other file is stored by its absolute path.

How an interview is saved after a step is described under [steps and undo](#steps-and-undo).

Both files use SQLite's write-ahead log. A commit is then one flush to the disk, and reading the list of interviews does not block the interview that is being edited. The price is that the newest changes are in a second file (`-wal`) until the last connection to the file closes. So **a file is whole only while it is closed**: an interview file when the interview is not open, and the study file when the study is locked or the app is not running. A study folder should be copied only then.

### Schema versions and migrations

Each file records the version of its schema. A change to the tables of a file comes with a migration:

- Raise `SCHEMA_VERSION` in the store, and add to its `MIGRATIONS` the step that converts a file of the previous version.
- A step is written once and never changed. It spells out the tables that it makes and does not take them from `SCHEMA`, which later versions change.
- Copy the schema as it was to `tests/old_schemas.py`, and add a test that opens a file built from it.

`database.open` runs the steps that a file needs, when the file is opened or listed. A file that cannot be converted, or that was made by a newer version of the app, is refused with a message for the user.

### Encryption

One password protects a study:

1. When a study is created, the backend makes a random 16-byte salt.
2. At every unlock, the password and the salt are stretched into a 256-bit key with PBKDF2-HMAC-SHA512 (256,000 iterations). This happens once per unlock, however many files the study has.
3. Every file of the study is opened with that key and that salt. SQLCipher encrypts each page of the file with AES-256 and authenticates it with HMAC-SHA512. The write-ahead log is encrypted in the same way.

SQLCipher keeps the salt as the first 16 bytes of every file, unencrypted. An interview file therefore opens with the password alone, and a file of another study is recognized before any key is tried.

Four facts follow from this design:

- **The key derivation is part of the file format.** A file does not record how its key was derived. After a change to the number of iterations, to the hash, or to the normalization of the password (NFC), no existing study opens.
- **The key stays in memory until the app exits.** Python cannot wipe it. It is never written to disk and never logged.
- **A damaged file reads as a wrong password.** SQLCipher cannot tell the two apart. Every other failure, such as a file that another program has locked, is reported as what it is.
- **The app contains no cryptography of its own.** The primitives come from SQLCipher, from OpenSSL and from Python's `hashlib`.

## Security

This section says what ALumenans protects, against whom, and what it leaves to the user.

### Threat model

What the app protects is the content of an interview: the transcript and everything that the user adds to it. It defends that content against three threats.

**1. Someone has the files of a study and does not know the password.** Examples are a lost or stolen laptop, a backup, a synced or shared drive, and a file that was sent by mistake.

- The study file and the interview files are [encrypted](#encryption).
- Nothing of an interview is written to disk anywhere else. The [recording is decoded in memory](#audio), and the transcriber returns the transcript through a pipe. There is no log file, because an error message may quote an interview: the log goes to the terminal that the app was started from, and an installed app has none.

**2. Another program tries to reach the running app.** Examples are a malicious website that is open in the user's browser, and a program that another user of the same computer runs. Both channels [between the frontend and the backend](#how-the-frontend-and-the-backend-talk) are protected:

- The bridge exists only inside the window. This follows from how pywebview works, and needs nothing from us.
- The server listens on a local address, which other programs can reach. It therefore answers only requests that carry [the window's secret](#who-may-talk-to-the-server).

**3. The content leaves the computer over the internet.** This takes no attacker: a mistake in our code would do, or a library that reports to its maker. The defense is that no process can both read a study and reach the internet:

- The backend holds the key and the decrypted interviews, and it never opens an internet connection. The transcriber runs with its libraries set to work offline.
- The [downloader](#jobs) is the only process that connects to the internet, and it knows nothing about any study.

### What the app does not protect against

- **Someone who knows the password.**
- **Malicious software that runs as the user, or a person at the unlocked computer.** While a study is unlocked, the key is in memory and the text is on the screen.
- **A weak password.** Someone who has the files can try passwords for as long as they like. The key derivation makes each attempt slow, and the app asks for at least 8 characters. Nothing else stands in the way.
- **Tampering.** Someone who can write to the study folder, without the password, can replace an interview file with an older copy of it, or with another file of the same study. The app does not notice, because every file of a study has the same key, and SQLCipher authenticates the pages of a file but not which file they belong to. That person still cannot read the content.

### What is not encrypted

| What | Why it matters |
|---|---|
| The recordings | They are the whole interview. The user stores them (see [below](#how-the-app-is-meant-to-be-used)). |
| The names of the files | An interview file is named after its recording when it is created, and is never renamed. If the name of the recording identifies the respondent, so does the name of the interview file, even after the recording is deleted. |
| The number of interviews, and the sizes and dates of their files | |
| The anonymized text that the user saves | By design: it is meant for others. |
| `.last-folder` in the [data folder](#where-the-app-keeps-its-files) | It holds the path of the study folder that was open last. |

### How the app is meant to be used

- **The recording is the user's responsibility.** The user records the interview and stores the file. The app reads recordings and never encrypts them.
- **The transcript is the app's responsibility.** From the moment a recording is transcribed, its text is on disk only inside the encrypted files of the study.
- **The files of a study are working files.** They are not meant to be shared with other people.
- **Nothing identifying is meant to be kept.** When the work on an interview is done, the user exports the anonymized interview and the anonymization key, stores the two separately, and deletes the interview and its recording. The export tab offers this deletion ("Forget the original"), and the app does not enforce it. It is an ordinary deletion of files: the app does not overwrite their data on the disk.

Two parts of this are not built yet: exporting the key, and restoring an interview from its anonymized text and the key.

<!-- ### Open questions

- Should the app take the recordings under its own encryption, instead of leaving them to the user?
- Should interview files have names that say nothing about the recording?
- A password cannot be changed, and making the key derivation stronger is a change of the file format (see [encryption](#encryption)). -->

## Packaging

ALumenans ships as two builds. CI makes both, with the scripts in `packaging/`.

- **Windows: an installer.** It installs for the current user only and needs no administrator rights.
- **macOS: a zip archive that holds the app**, for Apple Silicon and macOS 14 or newer. Apple has not notarized the app yet, so macOS refuses to open it the first time, and the user has to allow it in System Settings.

There is no pre-built version for Linux, but it runs on Linux from sources.

### What a build contains

- **Its own Python.** A complete CPython from [python-build-standalone](https://github.com/astral-sh/python-build-standalone).
- **Every package**, at the version that `uv.lock` names and with its hash checked.
- **The whole `src/alumenans` folder.**
- **The license texts** of everything above. A package without a license text fails the build.

The [models](models.md) are not part of a build. The app downloads them.

**The macOS app is built on Windows**, because a macOS app is only a folder with a fixed layout. Nothing can be compiled for a Mac during such a build, so a package with native code must have a wheel for macOS on Apple Silicon, and the build fails if it has none. This is also where the minimum of macOS 14 comes from: it is the oldest macOS for which onnxruntime and numpy have wheels.

### Where the app keeps its files

The app reads its own code and resources from wherever it is installed, and never writes there. Everything that it writes goes to one of two places.

**A study folder** is chosen by the user. It holds the study file and one file for each interview, all encrypted. The app writes nothing about a study anywhere else.

**The data folder** holds what belongs to the app and not to any study:

| File | Contents |
|---|---|
| `models/` | The downloaded [models](models.md), between one and two gigabytes for one language. |
| `.ui-language` | The interface language that the user chose. |
| `.last-folder` | The study folder that was open last, offered again at the next start. |

The data folder is the standard place for application data on each platform:

| Platform | Data folder |
|---|---|
| Windows | `%LOCALAPPDATA%\ALumenans` |
| macOS | `~/Library/Application Support/ALumenans` |
| Linux | `~/.local/share/ALumenans` |

An installed app and a repository checkout use the same folder, so the models are downloaded once. To use another folder, for example in a test, set the environment variable `ALUMENANS_DATA`.

On Windows the uninstaller removes the data folder. On a Mac the user deletes it by hand.

### The self-test

`python -m alumenans --self-test` (or `make self-test`) checks a build without opening a window and without any models. CI runs it on the installed Windows program and on the unpacked macOS app. The checks are in `src/alumenans/self_test.py`, and each is there because a build can be broken in a way that a checkout is not:

- **A native library does not load.** A package can be installed and still fail to import, when a library that it needs is missing or was built for another platform. The app imports most packages only when it first needs them, so such a build would open its window and fail later. The self-test imports every third-party module that the package imports.
- **A library loads from the machine and not from the build.** This is checked on Windows only, for the Visual C++ runtime: the machine that makes the build has it installed, and a user's machine may not.
- **A file is missing, or has lost its permission to execute.** The self-test fetches the frontend from the server, runs every language pack on a sentence, starts a child process, and runs the bundled ffmpeg.
- **The study files are not encrypted.** SQLCipher is a native extension. The self-test writes a study file, checks that its content cannot be read on disk, and checks that the file opens only with the right password.

<!-- TODO: document that a windows checkout would fail self-test -->

### Continuous integration

CI (`.github/workflows/ci.yml`) runs on every pull request and on every push to `main`. It runs the test suite on Linux, makes both builds, and runs the self-test on each build on its own platform. The macOS build is tested on macOS 15 — the oldest Apple Silicon runner hosted by GitHub. Every build is published to a public bucket (see `infra/README.md`), which is meant to use for testing without a GitHub account.

### Releases

A release is started by hand: in the Actions tab of the repository, run the workflow "Release" on the branch whose newest commit is to be released. The workflow picks the version, makes and tests both builds as CI does, and creates a draft release on GitHub with the two builds and their checksums.

- **Nobody sets the version.** A release takes the version of the newest release and raises its minor number. Only a release that is not the next minor one, such as 1.0.0, needs the version set first: `make set-version V=1.0.0`.
- **The branch keeps its old version number.** The release commits its version on top of the released commit and pushes only the tag, so the version in `main` is usually behind. This is expected.

## Glossary

Terms used throughout this guide, each with the place in the code where it lives.

- <a id="window"></a>**window**: the desktop window that pywebview opens. `window.py`
- <a id="web-engine"></a>**web engine**: the browser component inside the window. It belongs to the operating system and is not our code.
- <a id="frontend"></a>**frontend**: the HTML, CSS and JavaScript that the web engine runs. `resources/page/` (the code calls it "the page")
- <a id="backend"></a>**backend**: the Python process that the user starts. `python -m alumenans`
- <a id="bridge"></a>**bridge**: pywebview's mechanism that lets JavaScript in the frontend call Python functions in the backend. pywebview's own documentation calls it the "JS API". `api.py`, `client.js`
- <a id="operation"></a>**operation**: a Python function that the frontend can call over the bridge. `operations/`
- <a id="state"></a>**state**: one of the situations the session can be in, from `NoStudy` to `Open`. Each is a class in `session.py`.
- <a id="transition"></a>**transition**: an operation that may change the state of the session.
- <a id="server"></a>**server**: a small HTTP server inside the backend. Only the window can use it. `server.py`
- <a id="session"></a>**session**: the backend's record of where the user is in the app: no study, a locked study, an open interview, and so on. `session.py`
- <a id="handle"></a>**handle**: an object that owns an open encrypted file and a lock, and is closed by the session. `OpenStudy` and `OpenInterview` in `study/`
- <a id="study-file"></a>**study file**: the encrypted file `.study.alumenans` in the study folder, which holds what the interviews of a study share. `storage/study_store.py`
- <a id="interview-file"></a>**interview file**: the encrypted file of one interview, in the study folder. `storage/interview_store.py`
- <a id="store"></a>**store**: an open study file or interview file, with one method for each thing that is read or written. `StudyStore` and `InterviewStore` in `storage/`
- <a id="job"></a>**job**: work that runs in a child process, which the backend starts and can stop. `jobs.py`
- <a id="transcriber"></a>**transcriber**: the job that turns one recording into text. `transcription/worker.py` (the code calls it "the worker")
- <a id="downloader"></a>**downloader**: the job that downloads models. `models.py`
- <a id="interview"></a>**interview**: the transcript of one recording together with the user's annotations of it. `Interview` in `document/interview.py`
- <a id="transcript"></a>**transcript**: the text of a recording, as turns of words. `document/transcript.py`
- <a id="turn"></a>**turn**: a run of words that one speaker says.
- <a id="word"></a>**word**: a run of non-space characters in a transcript, punctuation included. It has an identifier and the time at which it is heard.
- <a id="span"></a>**span**: a run of adjacent words of one turn, written as the identifiers of its first and its last word.
- <a id="edit"></a>**edit**: a function that makes a new transcript from an old one. `document/editing.py`
- <a id="annotation"></a>**annotation**: something that the user said about an interview, and that the interview stores: a mention of an entity, a dismissal, a topic mark, a speaker's name.
- <a id="hint"></a>**hint**: something that the app found in the text and points out to the user: a proofreading flag or a finding of personal data. Hints are computed and never stored. `Hint` in `document/interview.py`
- <a id="step"></a>**step**: one change to the open interview. It is saved at once and can be undone.
- <a id="revision"></a>**revision**: the number of the current interview. It grows with every step, and the frontend sends it with every step that it asks for.
- <a id="language-pack"></a>**language pack**: everything that the backend knows about one recording language. It builds one `Language`. `languages/`
- <a id="chunk"></a>**chunk**: a stretch of 20 seconds of a recording, which the speech model reads at once. Two neighboring chunks overlap by 4 seconds. `transcription/recognition.py`
- <a id="probability-table"></a>**probability table**: what the speech model returns for a stretch of audio: for every frame, a probability for each piece of text that may be written there. The interview file keeps the table of the whole recording. `SpeechTable` in `document/speech_table.py`
- <a id="stitching"></a>**stitching**: making the probability table of a recording from the tables of its chunks. `transcription/joining.py` (the code calls it "joining")
- <a id="decoding"></a>**decoding**: reading the words of a recording from its probability table. `transcription/decoding.py`
- <a id="wording"></a>**wording**: what a text says, whatever its capitals and its punctuation marks. `Well,` and `well` are one wording.
- <a id="alternative"></a>**alternative**: another wording that the speech model considered for the audio of a word, with its probability relative to the wording that was written. Alternatives are computed from the probability table and are not stored. (The code calls them "other wordings".)
- <a id="diarization"></a>**diarization**: telling the voices of a recording apart, which says who speaks each word. `transcription/diarization.py`
- <a id="lexicon"></a>**lexicon**: everything that the app takes to be a word of the study's language: the dictionary, the fillers and the vocabularies. `lexicon.py`
- <a id="vocabulary"></a>**vocabulary**: a list of words and names that the dictionary lacks. An entry may say which category of personal data it names. `Vocabulary` in `lexicon.py`
- <a id="flag"></a>**flag**: a proofreading hint on a word that may be wrong. `proofreading.py`
- <a id="category"></a>**category**: what kind of personal data something is, such as a person or a place. It is a plain string, with an optional kind after a colon. `anonymization/__init__.py`
- <a id="detector"></a>**detector**: a function that finds personal data in the text of one turn, together with its name and its threshold. `Detector` in `anonymization/detectors.py`
- <a id="claim"></a>**claim**: what one detector says about one span: a category and a score.
- <a id="finding"></a>**finding**: a hint that the words of a span are personal data of some category. The policy makes findings from claims. `anonymization/findings.py`
- <a id="entity"></a>**entity**: something that the text names and that the user has decided about. It has a category and a decision: masked under a pseudonym, or left visible. `Entity` in `document/interview.py`
- <a id="mention"></a>**mention**: an annotation which says that the words of a span name an entity.
- <a id="occurrence"></a>**occurrence**: one point in the interview where something is named: a mention, an open finding, or the name of a speaker. It is fixed when the user has put it in an entity, and free otherwise. `Occurrence` in `anonymization/groups.py`
- <a id="group"></a>**group**: the occurrences that name one thing, as the anonymization tab shows them together. Groups are computed and never stored. `anonymization/groups.py`
- <a id="pseudonym"></a>**pseudonym**: the text that replaces the mentions of a masked entity.
- <a id="anonymization-key"></a>**anonymization key**: the list of groups with their decisions and pseudonyms, which maps the real names to the pseudonyms.
