"""Moves what earlier versions of ALumenans left on this computer to where
the app keeps its files now.

Run it once on a Mac or a Linux machine that ran an earlier version:

    .venv/bin/python tools/migrate_data.py

It is safe to run again: what is already in place is left alone. It moves
files without asking, because a move can be undone, and says what it moved.
It asks before it deletes anything.

It does three things:

1. Earlier versions kept the models and two small state files next to the
   code. They are moved to the data folder (`alumenans.paths.data_dir()`).
   With no arguments, the script looks in this checkout (`src/`), in
   `ALumenans.app` in the two Applications folders, and in `~/.alumenans`.
   To look elsewhere, name the folders or the `.app` as arguments; then
   only those are looked at.
2. Some models had other names inside the models folder. They are renamed.
3. Earlier versions ran GLiNER on PyTorch, from files that are of no use
   now. Some are in the Hugging Face cache, which other programs share. The
   script offers to delete them.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from alumenans.paths import data_dir, models_home  # noqa: E402

# The folder inside an app bundle that contains the package.
IN_BUNDLE = Path("Contents", "Resources", "app")
STATE_FILES = (".ui-language", ".last-folder")
# Old folders inside the models folder, and the name each model has now.
RENAMED = {
    "transcriber/asr": "gigaam-v3-e2e-ctc",
    "transcriber/vad": "silero-vad",
    "transcriber/embedding": "speaker-voices",
}
# The repositories that GLiNER on PyTorch was loaded from.
PYTORCH_REPOSITORIES = ("models--urchade--gliner_multi-v2.1", "models--microsoft--mdeberta-v3-base")

done = 0


def say(text: str) -> None:
    global done
    done += 1
    print(text)


def size(path: Path) -> str:
    files = [path] if path.is_file() else [item for item in path.rglob("*") if item.is_file()]
    megabytes = sum(item.stat().st_size for item in files) / 1e6
    return f"{megabytes / 1000:.1f} GB" if megabytes >= 1000 else f"{megabytes:.0f} MB"


def confirmed(question: str) -> bool:
    """Asks a yes-or-no question. The answer is no when nobody can answer."""

    if not sys.stdin.isatty():
        print(f"{question} [not asked: no terminal, so nothing is deleted]")
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def move(source: Path, target: Path) -> None:
    """Moves `source` to `target`. If `target` is already there, offers to
    delete `source`, which is then a second copy."""

    if source.is_symlink() or not source.exists():
        return
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(source, target)
        say(f"moved    {source}\n      -> {target}")
    else:
        offer_to_delete(source, f"{target} is already there")


def offer_to_delete(path: Path, why: str) -> None:
    if path.is_symlink() or not path.exists():
        return
    global done
    done += 1
    if confirmed(f"delete   {path} ({size(path)})? {why}."):
        shutil.rmtree(path) if path.is_dir() else path.unlink()
        print("deleted")
    else:
        print(f"left     {path}")


def remove_if_empty(folder: Path) -> None:
    if folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
        folder.rmdir()
        say(f"removed  {folder} (it was empty)")


def old_places(named: list[str]) -> list[Path]:
    """The folders where an earlier version may have written its files."""

    if named:
        folders = [Path(name).expanduser().resolve() for name in named]
        return [folder / IN_BUNDLE if folder.suffix == ".app" else folder for folder in folders]
    return [
        REPO / "src",
        Path("/Applications/ALumenans.app") / IN_BUNDLE,
        Path.home() / "Applications" / "ALumenans.app" / IN_BUNDLE,
        Path.home() / ".alumenans",
    ]


def adopt(old: Path) -> None:
    """Step 1: moves the models and the state files from `old` to the data folder."""

    models = old / "models"
    if models.is_symlink():
        print(f"skipped  {models}: it is a link, and nothing is moved through a link")
    elif models.is_dir():
        for model in sorted(models.iterdir()):
            move(model, models_home() / model.name)
        remove_if_empty(models)
    for name in STATE_FILES:
        if (old / name).is_file() and not (data_dir() / name).exists():
            move(old / name, data_dir() / name)


def rename() -> None:
    """Step 2: gives the models in the data folder the names they have now."""

    for old, new in RENAMED.items():
        move(models_home() / old, models_home() / new)
    remove_if_empty(models_home() / "transcriber")


def hugging_face_cache() -> Path:
    home = os.environ.get("HF_HOME") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache", "huggingface")
    return Path(os.environ.get("HF_HUB_CACHE") or Path(home, "hub"))


def clean() -> None:
    """Step 3: offers to delete the files that GLiNER on PyTorch used."""

    gliner = models_home() / "gliner-multi-v2.1"
    for name in (*PYTORCH_REPOSITORIES, ".locks"):
        offer_to_delete(gliner / name, "The app does not use it any more")
    for name in PYTORCH_REPOSITORIES:
        offer_to_delete(
            hugging_face_cache() / name,
            "ALumenans does not use it any more, but it is in the Hugging Face cache, where another program may",
        )


def main(arguments: list[str]) -> int:
    if sys.platform == "win32":
        print("This script is for macOS and Linux.")
        return 1
    print(f"data folder: {data_dir()}")
    for old in old_places(arguments):
        if old.is_dir() and old.resolve() != data_dir().resolve():
            adopt(old)
    rename()
    clean()
    if not done:
        print("Nothing to do: everything is in place.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
