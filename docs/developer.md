# ALumenans developer guide

This guide explains how ALumenans is built. It assumes that you know what the app does (see the [README](../README.md)) and that you can read Python and JavaScript.

For a map of the source code modules and their dependencies, generate the [module graph](#module-graph).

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

### Concurrency

pywebview runs every call from the frontend on a new thread, so two operations can run at the same time. The session has one lock, and only transitions take it: a transition holds the lock from the moment the session reads the state until the state is replaced. This is acceptable because transitions are short. The two things that take long, downloading models and transcribing, do not run inside a transition (see [jobs](#jobs) below). The slowest transitions are opening and decrypting an interview file, and checking a password. There is one exception: a transition that opens a system dialog, to choose a folder or a file, holds the lock for as long as the dialog is open. The dialog is modal, so the user cannot start anything else in the meantime.

Operations that do not change the state run without the lock. To maintain a consistent view of the study files, both handles (the study handle and the interview handle) have their own, separate locks that protect all file operations. For example, `study_view` is a plain operation, and `OpenStudy` ensures that its look at the study's folder does not run concurrently with the deletion of one of its files.

### Jobs

Two things take long and end on their own: downloading models and transcribing a recording. Each one is a [**job**](#job): work that the backend starts in a child process when it is needed.

- The [**transcriber**](#transcriber) turns one recording into text. It loads the speech models, sends the finished transcript back to the backend, and exits. Running it as a separate process means that the memory the speech models use is returned to the system before the models for finding personal data are loaded.
- The [**downloader**](#downloader) fetches the models for a study's language the first time a study in that language is opened. Doing this in a separate process also helps the security argument: the downloader is the only process that connects to the internet, and it knows nothing about the study: its only argument is the code of a language, and it never receives the key or the path of a file. The backend holds the key and the decrypted interviews, and it never opens an internet connection. So no process can both read a study and reach the internet.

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
    # How sure the speech model was of the text, and the other wordings
    # that it considered. Both are dropped when the user retypes the word.
    confidence: float | None
    alternatives: tuple[tuple[str, float], ...]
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

Both kinds of hint are computed in the same way. Several sources look at the text, and each returns `Evidence`: a span, the name of the source and a score. Then one policy function, which holds every threshold, decides which spans become flags or findings. Proofreading is in `proofreading.py`, and the search for personal data is in `anonymization/`.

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

## Packaging

<!-- TODO: how the Windows installer and the macOS app are built, what CI runs, and how a release is made. -->

### Where the app keeps its files

The app reads its own code and resources from wherever it is installed, and never writes there. Everything that it writes goes to one of two places.

**A study folder** is chosen by the user. It holds the study file and one file for each interview, all encrypted. The app writes nothing about a study anywhere else.

**The data folder** holds what belongs to the app and not to any study:

| File | Contents |
|---|---|
| `models/` | The downloaded models, several gigabytes. |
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

`python -m alumenans --self-test` (or `make self-test`) checks that a build works, without opening a window and without any models. CI runs it on the installed Windows program and on the unpacked macOS app, because some faults appear only there: a package that was left out of the build, a native library built for the wrong platform, a file that lost its permission to execute.

A new package that the app cannot start without must be added to `REQUIRED_MODULES` in the same file. Both build scripts read that list.

<!-- TODO: document that a windows checkout would fail self-test -->

## Tools

### Module graph

`make modules` draws every module of the package and the imports between them, and opens the picture in the browser. Click a module to read what it is for and what it imports; drag modules to rearrange them. The picture is made from the code each time (`tools/module_graph.py`), so it is never out of date.

## Vocabulary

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
