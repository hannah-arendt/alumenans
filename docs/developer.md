# ALumenans developer guide

This guide explains how ALumenans is built. It assumes that you know what the app does (see the [README](../README.md)) and that you can read Python and JavaScript.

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
  <img src="img/architecture.svg" width="880" alt="The window contains a web engine, which runs the frontend. The backend contains the server, the bridge, and the session with its operations. The frontend calls operations over the bridge and sends HTTP requests to the server. The backend starts two child processes, the transcriber and the downloader, and talks to each in JSON Lines. Everything runs on the user's computer except one internet connection, from the downloader to Hugging Face.">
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

- **The frontend always starts the conversation.** The backend never calls the frontend. For things that change on their own, such as the progress of a transcription, the frontend asks again on a timer while something is running.
- **The backend holds the state.** The frontend keeps no record of its own about which study is unlocked or which interview is open. Every reply that changes this tells the frontend where the [session](#session) is now, and the frontend draws what it was told.

### Who may talk to the server

A server on 127.0.0.1 can be reached by every program on the computer, and by a malicious website open in the user's browser. The server therefore answers only the app's own window:

- When the backend starts, it makes a random **secret**. It gives the secret to the window as part of the window's URL, which is passed inside the process and never sent over a network connection.
- The frontend sends the secret back with every request. The server refuses a request for audio, or an error report, that does not carry it.
- The frontend's own files are served without the secret. They are the same for everyone and contain nothing private.
- Every request must also be addressed to exactly `127.0.0.1` and the server's port. This blocks a trick (DNS rebinding) by which a website can make a browser treat a local server as part of that website.

### Child processes

Two jobs run outside the backend process. The backend starts each one when it is needed and reads what it reports from the child's standard output. The reports are in [JSON Lines](https://jsonlines.org/): one JSON object per line.

- The [**transcriber**](#transcriber) turns one recording into text. It loads the speech models, sends the finished transcript back to the backend, and exits. Running it as a separate process means that the memory the speech models use is returned to the system before the models for finding personal data are loaded.
- The [**downloader**](#downloader) fetches the models for a study's language the first time a study in that language is opened. It is the only part of the app that uses the internet. The backend and the transcriber never open a connection to another computer.

### What happens at startup

1. The user starts the app, which runs `python -m alumenans` (`__main__.py`, then `main` in `app.py`).
2. The backend creates the session and starts the server on a free port, in a background thread.
3. The backend opens the window and gives it the server's URL with the secret.
4. The web engine loads `index.html` and the scripts from the server. From then on the frontend calls operations over the bridge.
<!-- TODO: currently only transcription is stopped, but soon this will be true for downloads also. -->
5. When the user closes the window, the backend stops any child processes that are still running, shuts the server down and exits.

## Vocabulary

Terms used throughout this guide, each with the place in the code where it lives.

- <a id="window"></a>**window**: the desktop window that pywebview opens. `window.py`
- <a id="web-engine"></a>**web engine**: the browser component inside the window. It belongs to the operating system and is not our code.
- <a id="frontend"></a>**frontend**: the HTML, CSS and JavaScript that the web engine runs. `resources/page/` (the code calls it "the page")
- <a id="backend"></a>**backend**: the Python process that the user starts. `python -m alumenans`
- <a id="bridge"></a>**bridge**: pywebview's mechanism that lets JavaScript in the frontend call Python functions in the backend. pywebview's own documentation calls it the "JS API". `api.py`, `client.js`
- <a id="operation"></a>**operation**: a Python function that the frontend can call over the bridge. `operations/`
- <a id="server"></a>**server**: a small HTTP server inside the backend. Only the window can use it. `server.py`
- <a id="session"></a>**session**: the backend's record of where the user is in the app: no study, a locked study, an open interview, and so on. `session.py`
- <a id="transcriber"></a>**transcriber**: a child process that turns one recording into text and exits. `transcription/worker.py` (the code calls it "the worker")
- <a id="downloader"></a>**downloader**: a child process that downloads models and exits. `models.py`
