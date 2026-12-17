"""Build and launch the independent Unity player with locally prepared models."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp

from .geometry import export_blend, inspect_motion_references


ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"


def installed_unity():
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    candidates = [
        *program_files.glob("Unity */Editor/Unity.exe"),
        *(program_files / "Unity" / "Hub" / "Editor").glob("*/Editor/Unity.exe"),
    ]
    return max(candidates, key=lambda path: path.stat().st_mtime, default=None)


def ensure_player(unity=None):
    sources = sorted(path for path in (ROOT / "player").rglob("*") if path.suffix in {".cs", ".shader"})
    digest = sha256()
    for source in sources:
        digest.update(source.relative_to(ROOT).as_posix().encode())
        digest.update(source.read_bytes())
    directory = LOCAL / "player" / digest.hexdigest()[:16]
    executable = directory / "BlitzRange.exe"
    if executable.is_file() and (directory / "complete").is_file():
        return executable
    unity = unity or installed_unity()
    if unity is None or not unity.is_file():
        raise ValueError("Для первой сборки полигона нужен установленный Unity с модулем Windows")

    project = LOCAL / ("unity-range-" + directory.name)
    assets = project / "Assets"
    for source in sources:
        destination = assets / source.relative_to(ROOT / "player")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    packages = project / "Packages"
    packages.mkdir(exist_ok=True)
    (packages / "manifest.json").write_text(json.dumps({"dependencies": {
        "com.unity.modules.physics": "1.0.0",
        "com.unity.modules.imgui": "1.0.0",
        "com.unity.modules.imageconversion": "1.0.0",
    }}), encoding="utf-8")
    directory.mkdir(parents=True, exist_ok=True)
    log = directory / "unity-build.log"
    try:
        result = subprocess.run(
            [str(unity), "-batchmode", "-nographics", "-quit", "-projectPath", str(project),
             "-buildTarget", "StandaloneWindows64", "-executeMethod", "BuildRange.BuildWindows",
             "-logFile", str(log)],
            env={**os.environ, "BLITZ_PLAYER_OUTPUT": str(executable)}, timeout=600, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Unity не завершил сборку полигона. Журнал {log}") from exc
    if result.returncode or not executable.is_file():
        raise RuntimeError(f"Unity не собрал Windows-приложение. Журнал {log}")
    (directory / "complete").touch()
    return executable


def prepare_vehicle(root, source, dvpl, blender, variant, motion=""):
    cache = LOCAL / "drive"
    cache.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="vehicle-", dir=cache))
    stage = folder / "source.blend"
    try:
        stats = export_blend(root, source, dvpl, blender, stage, motion=motion, vehicle_variant=variant)
        worker = Path(__file__).with_name("blender_game_export.py")
        try:
            result = subprocess.run(
                [str(blender.resolve()), "--background", str(stage), "--python-exit-code", "1",
                 "--python", str(worker), "--", str(folder)],
                capture_output=True, check=False, timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Blender не завершил подготовку модели для Unity за 5 минут") from exc
        data = folder / "vehicle.json"
        if result.returncode or not data.is_file():
            logs = (result.stdout + result.stderr).decode("utf-8", errors="replace")
            raise RuntimeError(f"Не удалось подготовить модель для Unity\n{logs[-2500:]}")
        return data, stats
    finally:
        if stage.is_file():
            stage.unlink()


def prepare_playable(root, source, dvpl, blender, variant="default", unity=None):
    executable = ensure_player(unity)
    warning = ""
    try:
        options = inspect_motion_references(root, source, dvpl)
        clips = [ref for ref, problem in options.items() if problem is None]
    except (OSError, ValueError, RuntimeError) as exc:
        warning = str(exc)
        clips = []
    motion = min(clips, key=lambda ref: "idle" not in ref.casefold()) if clips else ""
    try:
        data, stats = prepare_vehicle(root, source, dvpl, blender, variant, motion)
    except ValueError as exc:
        if not motion:
            raise
        warning = f"Клип {motion} пропущен: {exc}"
        data, stats = prepare_vehicle(root, source, dvpl, blender, variant)
    return executable, data, stats, warning


def launch_player(executable, data, *arguments):
    return subprocess.Popen([str(executable), "--vehicle", str(data), *arguments], cwd=executable.parent)
