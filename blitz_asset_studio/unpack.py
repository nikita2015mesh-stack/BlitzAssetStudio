"""Prepare private copies for decoders and publish completed outputs."""

from contextlib import contextmanager
from pathlib import Path
import os
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory

from .formats import unpacked_name


def input_path(root: Path, source: Path) -> Path:
    source = (root / source).resolve(strict=True)
    if not source.is_relative_to(root.resolve()) or not source.is_file():
        raise ValueError(f"Файл должен находиться в выбранной папке: {source}")
    return source


def output_path(root: Path, target: Path) -> Path:
    target = target.resolve()
    if target.is_relative_to(root.resolve()) or any((parent / "content/base/res").is_dir() for parent in target.parents) or any(
        (parent / exe).is_file() for parent in target.parents for exe in ("tanksblitz.exe", "Tanki.exe", "Korabli.exe")
    ):
        raise ValueError(f"Выберите место результата вне исходной папки: {target}")
    if target.exists():
        raise FileExistsError(f"Результат уже существует: {target}")
    return target


def publish(staged: Path, target: Path) -> None:
    if os.name == "nt":
        staged.rename(target)  # On Windows rename fails if the destination exists.
    else:
        os.link(staged, target)


def check_dvpl(path: Path) -> int:
    size = path.stat().st_size
    with path.open("rb") as stream:
        if size < 20:
            raise ValueError("Неполный контейнер DVPL")
        stream.seek(-20, os.SEEK_END)
        expected, packed, _crc, _compression, magic = struct.unpack("<IIII4s", stream.read(20))
    if magic != b"DVPL" or packed != size - 20:
        raise ValueError("Некорректный заголовок DVPL в конце файла")
    return expected


def run_dvpl(executable: Path | None, folder: Path) -> Path:
    if executable is None or not executable.is_file():
        raise ValueError("Укажите путь к рабочему dvpl.exe")
    expected = check_dvpl(folder / "payload.dvpl")
    try:
        result = subprocess.run(
            [str(executable.resolve()), "payload.dvpl"],
            cwd=folder, capture_output=True, timeout=300, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Распаковщик DVPL не завершился за 5 минут") from exc
    output = folder / "payload"
    if result.returncode or not output.is_file() or output.stat().st_size != expected:
        details = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Ошибка DVPL ({result.returncode}): {details or 'проверьте размер результата'}")
    return output


@contextmanager
def prepared_copy(source: Path, executable: Path | None = None, staging_parent: Path | None = None):
    with TemporaryDirectory(prefix="blitz-", dir=staging_parent) as folder_name:
        folder = Path(folder_name)
        packed = source.suffix.casefold() == ".dvpl"
        copy = folder / ("payload.dvpl" if packed else "payload")
        shutil.copyfile(source, copy)
        if packed:
            copy = run_dvpl(executable, folder)
        yield copy


def unpack_file(root: Path, source: Path, destination: Path, executable: Path | None) -> Path:
    source = input_path(root, source)
    if source.suffix.casefold() != ".dvpl":
        raise ValueError(f"Ожидался файл DVPL: {source.name}")
    name = unpacked_name(source.name)
    if not name or (os.name == "nt" and os.path.isreserved(name)):
        raise ValueError(f"Недопустимое имя результата: {name}")
    target = output_path(root, destination / source.relative_to(root.resolve()).with_name(name))
    target.parent.mkdir(parents=True, exist_ok=True)
    with prepared_copy(source, executable, target.parent) as staged:
        publish(staged, target)
    return target


def unpack_batch(root: Path, sources, destination: Path, executable: Path | None, progress=None):
    outputs = []
    errors = []
    for index, source in enumerate(sources, start=1):
        try:
            outputs.append(unpack_file(root, source, destination, executable))
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(f"{source}: {exc}")
        if progress:
            progress(index)
    return outputs, errors

