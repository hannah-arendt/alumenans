"""The models the program downloads: what each is made of, where it lies
and whether it is there.

A model is a record. A language names the models it needs (its speech
model, and whatever its detectors use), and shared code names those that
have nothing to do with language. Two languages that name the same record
share one copy. Every model lies in its own folder under the program's
models folder, and is ready when its files are there.

Downloading runs in a process of its own (`python -m alumenans.models`)
and loads nothing: the processes that load models never touch the network.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping

from alumenans.i18n import t
from alumenans.paths import INSTALL_ROOT, child_environment, models_home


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
    # Whether the folder is laid out as a Hugging Face cache, a folder for
    # each repository, which is how the libraries that load some models
    # look for them. Otherwise the files lie in the folder itself.
    as_cache: bool = False
    # Where an earlier version of the program kept the model, if it did:
    # given the model, the folders to move and where to.
    formerly: Callable[["Model"], Iterable[tuple[Path, Path]]] | None = None

    @property
    def folder(self) -> Path:
        return models_home() / self.name

    def _files(self) -> Iterator[str]:
        """Each file as a pattern under the folder."""

        for repository, files in self.repositories.items():
            where = f"{_cache_folder(repository)}/snapshots/*/" if self.as_cache else ""
            yield from (where + file for file in files)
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


def _cache_folder(repository: str) -> str:
    return "models--" + repository.replace("/", "--")


def once_in(folder: str) -> Callable[[Model], Iterable[tuple[Path, Path]]]:
    """The model lay in this folder of the models folder."""

    return lambda model: [(models_home() / folder, model.folder)]


def once_in_the_shared_cache(model: Model) -> Iterable[tuple[Path, Path]]:
    """The model lay in the Hugging Face cache that all programs of the
    person share, where an uninstall left it behind."""

    home = os.environ.get("HF_HOME") or Path(
        os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache", "huggingface"
    )
    cache = Path(os.environ.get("HF_HUB_CACHE") or Path(home, "hub"))
    return [
        (cache / _cache_folder(repository), model.folder / _cache_folder(repository))
        for repository in model.repositories
    ]


# Finding where speech is, and telling voices apart: no language is in them.
SPEECH_FINDER = Model(
    "silero-vad",
    {"istupakov/silero-vad-onnx": ("config.json", "silero_vad.onnx")},
    formerly=once_in("transcriber/vad"),
)
VOICE_FILE = "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx"
VOICES = Model(
    "speaker-voices",
    addresses={
        VOICE_FILE: "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
        f"speaker-recongition-models/{VOICE_FILE}"
    },
    formerly=once_in("transcriber/embedding"),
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


def bring_over(models: Iterable[Model]) -> None:
    """Moves each model that an earlier version kept elsewhere into its
    folder, so that nobody downloads it again and nothing is left behind."""

    for model in models:
        if model.formerly is None or model.ready():
            continue
        for old, new in model.formerly(model):
            if old.is_dir() and not new.exists():
                new.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(old, new)


def missing(models: Iterable[Model]) -> list[Model]:
    return [model for model in models if not model.ready()]


def download(model: Model, report: Callable[[str], None] = lambda message: None) -> None:
    """Downloads the model's files. The only place that reaches the
    network, and it loads nothing."""

    from huggingface_hub import snapshot_download

    report(t("models.downloading", name=model.name))
    model.folder.mkdir(parents=True, exist_ok=True)
    for repository, files in model.repositories.items():
        where = {"cache_dir": model.folder} if model.as_cache else {"local_dir": model.folder}
        snapshot_download(repository, allow_patterns=list(files), **where)
    for file, address in model.addresses.items():
        destination = model.folder / file
        partial = destination.with_suffix(destination.suffix + ".part")
        request = urllib.request.Request(address, headers={"User-Agent": "ALumenans"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
                shutil.copyfileobj(response, out, 1024 * 1024)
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


def prepare(language=None, progress: Callable[[str], None] = lambda message: None) -> str | None:
    """Makes sure the models of a language are there, or with no language
    the shared ones: brings over what an earlier version kept elsewhere and
    downloads the rest, in a process of its own. Returns what went wrong,
    or None."""

    from alumenans.transcription.service import worker_python

    models = of(language) if language else SHARED
    try:
        bring_over(models)
        if not missing(models):
            return None
        log.info("downloading the models that are missing: %s", ", ".join(model.name for model in missing(models)))
        # Loading the detectors puts this process offline (`detectors.Loading`);
        # the download is the one child that must reach the network.
        environment = {**child_environment(), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
            environment.pop(name, None)
        process = subprocess.Popen(
            [str(worker_python()), "-m", "alumenans.models", *([language.code] if language else [])],
            cwd=INSTALL_ROOT if INSTALL_ROOT.is_dir() else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert process.stdout is not None
        error = None
        for line in process.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("progress"):
                progress(event["progress"])
            error = event.get("error") or error
        if process.wait() or missing(models):
            return str(error or t("models.failed"))[:400]
    except Exception as failure:
        return str(failure)[:400]
    return None


def main(arguments: list[str]) -> int:
    """Gets the models of the language whose code is given, or the shared
    ones: brings over what an earlier version kept elsewhere and downloads
    the rest, reporting in JSON lines. Run as a module; it is also how a
    checkout gets its models without the window."""

    from alumenans import languages

    def say(**event):
        print(json.dumps(event, ensure_ascii=False), flush=True)

    try:
        wanted = of(languages.get(arguments[0])) if arguments else SHARED
        bring_over(wanted)
        for model in missing(wanted):
            download(model, lambda message: say(progress=message))
    except Exception as failure:
        say(error=str(failure)[:400] or type(failure).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
