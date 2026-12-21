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
from alumenans.paths import child_environment, models_home, worker_python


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


def download(model: Model, report: Callable[[str], None] = lambda message: None) -> None:
    """Downloads the model's files. The only place that reaches the
    network, and it loads nothing."""

    from huggingface_hub import snapshot_download

    report(t("models.downloading", name=model.name))
    model.folder.mkdir(parents=True, exist_ok=True)
    for repository, files in model.repositories.items():
        snapshot_download(repository, allow_patterns=list(files), local_dir=model.folder)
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
    """Makes sure that the models of a language are there, or, with no
    language, the shared ones. Models that are missing are downloaded in a
    process of its own. Returns a message that says what went wrong, or None."""

    models = of(language) if language else SHARED
    try:
        if not missing(models):
            return None
        log.info("downloading the models that are missing: %s", ", ".join(model.name for model in missing(models)))
        process = subprocess.Popen(
            [str(worker_python()), "-m", "alumenans.models", *([language.code] if language else [])],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**child_environment(), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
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
    """Downloads the missing models of the language whose code is given,
    or, with no code, the shared ones. Reports its progress in JSON Lines.

    The app runs this as a child process (`python -m alumenans.models ru`).
    A developer can run the same command to get the models without the
    window."""

    from alumenans import languages

    def say(**event):
        print(json.dumps(event, ensure_ascii=False), flush=True)

    try:
        wanted = of(languages.get(arguments[0])) if arguments else SHARED
        for model in missing(wanted):
            download(model, lambda message: say(progress=message))
    except Exception as failure:
        say(error=str(failure)[:400] or type(failure).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
