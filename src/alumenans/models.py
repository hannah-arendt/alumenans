"""The models the program downloads: what each is made of, where it lies
and whether it is there.

A model is a record. A language names the models it needs (its speech
model, and whatever its detectors use), and shared code names those that
have nothing to do with language. Two languages that name the same record
share one copy. Every model lies in its own folder under the program's
models folder, and is ready when its files are there.

Downloading runs in a process of its own (`python -m alumenans.models`),
which the app starts as a job (see `alumenans.jobs`). It loads nothing: the
processes that load models never touch the network.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping

from alumenans import jobs
from alumenans.i18n import t
from alumenans.paths import models_home


log = logging.getLogger(__name__)


@dataclass(frozen=True, eq=False)  # one record is one model: compared by identity
class Model:
    # Its folder under the models folder.
    name: str
    # The files it is made of, for each Hugging Face repository they come
    # from. They are what is downloaded and what makes the model complete.
    repositories: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Files that come from an address of their own: the address of each.
    addresses: Mapping[str, str] = field(default_factory=dict)

    @property
    def folder(self) -> Path:
        return models_home() / self.name

    def _files(self) -> Iterator[str]:
        """Each file as a pattern under the folder."""

        for files in self.repositories.values():
            yield from files
        yield from self.addresses

    def ready(self) -> bool:
        return all(any(self.folder.glob(file)) for file in self._files())


@dataclass(frozen=True)
class Speech:
    """A model that turns speech into words, one that `onnx-asr` loads."""

    model: Model
    # The name `onnx-asr` knows it by, and the variant of its files.
    onnx_asr: str
    quantization: str | None = None


# Finding where speech is, and telling voices apart: no language is in them.
SPEECH_FINDER = Model(
    "silero-vad",
    {"istupakov/silero-vad-onnx": ("config.json", "silero_vad.onnx")},
)
VOICE_FILE = "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx"
VOICES = Model(
    "speaker-voices",
    addresses={
        VOICE_FILE: "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
        f"speaker-recongition-models/{VOICE_FILE}"
    },
)
SHARED = (SPEECH_FINDER, VOICES)


def of(language) -> tuple[Model, ...]:
    """Every model a language needs, the shared ones first, each once."""

    named = [
        *SHARED,
        *([language.speech.model] if language.speech else []),
        *(model for detector in language.detectors for model in detector.models),
    ]
    return tuple(dict.fromkeys(named))


def missing(models: Iterable[Model]) -> list[Model]:
    return [model for model in models if not model.ready()]


class _Counter:
    """Counts the bytes that downloads have fetched so far."""

    def __init__(self) -> None:
        self._copied = 0
        # The progress bars of each download that `huggingface_hub` made.
        self._bars: list[list] = []

    def add(self, size: int) -> None:
        self._copied += size

    def bars(self) -> type:
        """Returns a class of progress bar for one download by
        `huggingface_hub`. The bars draw nothing and are only counted."""

        from huggingface_hub.utils import tqdm

        mine: list = []
        self._bars.append(mine)

        class Bar(tqdm):
            def __init__(self, *arguments, **options) -> None:
                # A bar that is disabled does not count, and without a
                # terminal the library disables it.
                options["disable"] = False
                options["file"] = _Nowhere()
                super().__init__(*arguments, **options)
                if options.get("unit") == "B":
                    mine.append(self)

        return Bar

    def fetched(self) -> int:
        # The library keeps two bars of bytes for a download: what came
        # over the network, and what was written to the file. A large file
        # is written only at the end, and a small one may not be counted
        # on the network. The one that is further is how far the download
        # is.
        return self._copied + sum(max((bar.n for bar in bars), default=0) for bars in self._bars)


class _Nowhere:
    """A stream that drops what is written to it."""

    def write(self, text: str) -> None:
        pass

    def flush(self) -> None:
        pass


def download(model: Model, counter: _Counter | None = None) -> None:
    """Downloads the model's files. This and `_download_size` are the only
    code that reaches the network, and neither loads anything."""

    from huggingface_hub import snapshot_download

    counter = counter or _Counter()
    model.folder.mkdir(parents=True, exist_ok=True)
    for repository, files in model.repositories.items():
        snapshot_download(repository, allow_patterns=list(files), local_dir=model.folder, tqdm_class=counter.bars())
    for file, address in model.addresses.items():
        destination = model.folder / file
        partial = destination.with_suffix(destination.suffix + ".part")
        request = urllib.request.Request(address, headers={"User-Agent": "ALumenans"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
                while piece := response.read(1024 * 1024):
                    out.write(piece)
                    counter.add(len(piece))
                expected = int(response.headers.get("Content-Length") or 0)
            # A connection that closes early ends the copy without an error,
            # and a file that is there counts as downloaded for good.
            size = partial.stat().st_size
            if not size or (expected and size != expected):
                raise RuntimeError(t("models.incomplete", name=model.name))
            os.replace(partial, destination)
        finally:
            partial.unlink(missing_ok=True)
    if not model.ready():
        raise RuntimeError(t("models.incomplete", name=model.name))


def _clear_partial_files(model: Model) -> None:
    """Deletes the partial files that an interrupted download of the model
    left behind.

    `huggingface_hub` downloads each file under a temporary name that is
    unique to the process, and deletes it if the download fails. A process
    that is terminated deletes nothing, and no later download uses the
    file again, so it would stay for ever."""

    for partial in (model.folder / ".cache" / "huggingface" / "download").rglob("*.incomplete"):
        partial.unlink(missing_ok=True)


def _download_size(models: Iterable[Model]) -> int | None:
    """Returns how many bytes a download of the models will fetch, or None
    if that cannot be found out."""

    from huggingface_hub import snapshot_download

    total = 0
    try:
        for model in models:
            for repository, files in model.repositories.items():
                listed = snapshot_download(
                    repository,
                    allow_patterns=list(files),
                    local_dir=model.folder,
                    dry_run=True,
                    # Without this the library draws a bar on standard error.
                    tqdm_class=_Counter().bars(),
                )
                total += sum(file.file_size for file in listed if file.will_download)
            for address in model.addresses.values():
                request = urllib.request.Request(address, method="HEAD", headers={"User-Agent": "ALumenans"})
                with urllib.request.urlopen(request, timeout=60) as response:
                    total += int(response.headers["Content-Length"])
    except Exception:
        log.exception("the size of the download is not known")
        return None
    return total or None


def _megabytes(size: int) -> str:
    return t("models.megabytes", n=round(size / 1_000_000))


def download_missing(models: Iterable[Model], report: Callable[[str, float | None], None]) -> None:
    """Downloads those of the models that are missing.

    While it downloads, it calls `report` twice a second with a sentence
    for the user and the fraction of the download that has arrived. The
    fraction is None if the size of the download is not known."""

    wanted = missing(models)
    for model in wanted:
        _clear_partial_files(model)
    total = _download_size(wanted)
    counter = _Counter()
    over = threading.Event()

    def say() -> None:
        if total is None:
            report(_megabytes(counter.fetched()), None)
            return
        arrived = min(total, counter.fetched())
        report(t("models.downloading_part", arrived=_megabytes(arrived), total=_megabytes(total)), arrived / total)

    def watch() -> None:
        while not over.wait(0.5):
            say()

    watcher = threading.Thread(target=watch, daemon=True, name="download-progress")
    try:
        for model in wanted:
            # For the log: the app logs what a job writes to standard error.
            print(f"downloading the model {model.name}", file=sys.stderr, flush=True)
            say()
            if not watcher.is_alive():
                watcher.start()
            download(model, counter)
            say()
    finally:
        over.set()


def main(arguments: list[str]) -> int:
    """Downloads the missing models of the language whose code is given,
    or, with no code, the shared ones. Reports as a job does (see
    `alumenans.jobs`).

    The app runs this as a child process (`python -m alumenans.models ru`).
    A developer can run the same command to get the models without the
    window."""

    from alumenans import languages

    reporter = jobs.Reporter(jobs.open_channel())
    try:
        download_missing(of(languages.get(arguments[0])) if arguments else SHARED, reporter.progress)
    except Exception as failure:
        reporter.error(str(failure)[:400] or type(failure).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
