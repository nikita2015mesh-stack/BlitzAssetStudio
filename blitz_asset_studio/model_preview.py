"""Prepare a readable model preview with a local game icon when available."""

from dataclasses import dataclass
from collections import Counter
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock

from .animation import read_clip, skeletal_channels
from .catalog import Asset
from .formats import inspect_file, unpacked_name
from .geometry import inspect_motion_references, prepare_geometry, scene_source
from .media import convert
from .scene import read_geometry_records
from .scene_model import companion, load_scene, resolve_reference
from .tank_catalog import Tank
from .unpack import input_path, output_path, prepared_copy, publish
from .vehicle import demo_aim, entity_indices, find_vehicle, vehicle_mounts


THUMBNAIL_SIZE = (76, 44)
PREVIEW_SIZE = (608, 352)
_PREVIEW_LOCK = Lock()


@dataclass(frozen=True)
class ModelPreview:
    text: str
    picture: bytes
    casemate: bool = False


def has_casemate(model, vehicle):
    if not vehicle.variants or vehicle.extra_turret_slots:
        return False
    indices = entity_indices(model)
    try:
        return all(vehicle_mounts(model, indices, variant)[0] is None for variant in vehicle.variants)
    except ValueError:
        return False


@dataclass(frozen=True)
class SceneAnimation:
    scene: Asset
    reference: str
    variant: str = ""
    aim_demo: bool = False


def thumbnail(root, asset, dvpl):
    with TemporaryDirectory(prefix="blitz-thumb-") as work:
        png = convert(root, Path(asset.path), Path(work) / "icon.png", dvpl, image_size=THUMBNAIL_SIZE)
        return png.read_bytes()


def picture_preview(root, asset, dvpl):
    with TemporaryDirectory(prefix="blitz-picture-") as work:
        png = convert(root, Path(asset.path), Path(work) / "preview.png", dvpl, image_size=PREVIEW_SIZE)
        return png.read_bytes()


def paired_scenes(catalog):
    for scene in catalog.search(fmt="sc2"):
        if catalog.by_path(scene.logical_path) == scene and catalog.companion(scene) is not None:
            yield scene


def vehicle_animation_choices(root, scene, dvpl, warnings, vehicle_id=""):
    try:
        vehicle = find_vehicle(root, Path(scene.path), dvpl, vehicle_id)
        if not vehicle.variants or vehicle.extra_turret_slots:
            return []
        with prepared_copy(vehicle.scene, dvpl) as path:
            data = load_scene(path)
    except (OSError, RuntimeError, ValueError) as exc:
        warnings.append(f"{scene.name}  •  Анимация машины  •  {exc}")
        return []

    names = entity_indices(data)
    source = vehicle.yaml.relative_to(root).as_posix()
    counts = Counter(variant.key for variant in vehicle.variants)
    choices = []
    for variant in vehicle.variants:
        aim_demo = variant.recoil is None
        if aim_demo and not demo_aim(variant):
            continue
        try:
            vehicle_mounts(data, names, variant)
        except ValueError as exc:
            warnings.append(f"{scene.name}  •  Анимация машины  •  {exc}")
        else:
            key = variant.xml_key if counts[variant.key] > 1 else variant.key
            choices.append(SceneAnimation(scene, source, key, aim_demo))
    return sorted(choices, key=lambda choice: choice.aim_demo)


def motion_choices(catalog, tanks, row, dvpl):
    """Offer whole-tank demonstrations and compatible clips for a catalog row."""
    if isinstance(row, Tank):
        scenes = [row.scene]
        scenes.extend(scene for scene in paired_scenes(catalog)
                      if scene != row.scene and tanks.for_asset(scene) == row)
    else:
        scene = catalog.companion(row) if row.format == "scg" else row
        scenes = [scene] if scene is not None else []

    choices, warnings = [], []
    if scenes and (tank := tanks.for_asset(scenes[0])) and scenes[0].logical_path == tank.scene.logical_path:
        choices.extend(vehicle_animation_choices(catalog.root, scenes[0], dvpl, warnings, tank.game_id))
    for scene in scenes:
        try:
            options = inspect_motion_references(catalog.root, Path(scene.path), dvpl)
        except (OSError, RuntimeError, ValueError) as exc:
            warnings.append(f"{scene.name}  •  {exc}")
            continue
        for ref, problem in options.items():
            if problem is None:
                choices.append(SceneAnimation(scene, ref))
            else:
                warnings.append(f"{scene.name}  •  {ref}  •  {problem}")
    return choices, warnings


def find_animation_scene(catalog, asset, tanks, tank, hangar, dvpl):
    root = catalog.root
    source = input_path(root, Path(asset.path))
    logical_source = source.with_name(unpacked_name(source.name))
    with prepared_copy(source, dvpl) as prepared:
        clip = read_clip(prepared)
    directory = Path(asset.path).parent
    candidates = []
    for scene in paired_scenes(catalog):
        folder = Path(scene.path).parent
        if (tank and tanks.for_asset(scene) == tank or hangar and hangar.scene == scene
                or folder == directory or folder == directory.parent and directory.name.casefold() in {"animation", "anim"}):
            candidates.append(scene)
    incompatible = None
    for scene in candidates:
        original = input_path(root, Path(scene.path))
        try:
            with prepared_copy(original, dvpl) as prepared:
                data = load_scene(prepared)
            for entity in data.entities:
                for ref in entity.motions:
                    actual = resolve_reference(root, original, ref)
                    if actual:
                        actual = actual.resolve()
                    if actual and actual.with_name(unpacked_name(actual.name)) == logical_source:
                        if not entity.has_skinned_mesh:
                            raise ValueError(f"В узле {entity.name} отсутствует скелет с привязкой к сетке")
                        skeletal_channels(clip, {joint.uid for joint in entity.joints})
                        return scene, ref
        except (OSError, RuntimeError, ValueError) as exc:
            incompatible = str(exc)
    message = "В каталоге не найдена сцена SC2 с совместимой привязкой этого клипа"
    if incompatible:
        message += f"\n{incompatible}"
    raise ValueError(message)


def hangar_picture(root, model, dvpl, blender):
    if blender is None or not blender.is_file():
        raise ValueError("Укажите blender.exe в настройках, чтобы построить изображение ангара")
    source = scene_source(root, Path(model.scene.path))
    cache = Path(__file__).resolve().parents[1] / ".local" / "hangar-previews"
    worker = Path(__file__).with_name("blender_preview.py")
    geometry = companion(source, ".scg")
    inputs = [source, worker]
    if geometry:
        inputs.append(input_path(root, geometry))
    for version in (root / "Data" / "version.txt", root / "Data" / "version.txt.dvpl"):
        if version.is_file():
            inputs.append(version)
            break
    stamp = []
    for path in inputs:
        info = path.stat()
        stamp.append((str(path), info.st_mtime_ns, info.st_size))
    key = sha256(repr(stamp).encode("utf-8")).hexdigest()
    target = cache / f"{key}.png"
    if target.is_file():
        return target.read_bytes()
    with _PREVIEW_LOCK:
        if target.is_file():
            return target.read_bytes()
        target = output_path(root, target)
        cache.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="render-", dir=cache) as work:
            folder = Path(work)
            output = folder / "preview.png"
            with prepare_geometry(root, source, dvpl) as (scg, label), prepared_copy(source, dvpl, folder) as sc2:
                try:
                    result = subprocess.run(
                        [str(blender.resolve()), "--background", "--factory-startup", "--threads", "4",
                         "--python-exit-code", "1", "--python", str(worker), "--",
                         str(scg), label, str(sc2), str(source), str(root.resolve()),
                         str(dvpl.resolve()) if dvpl else "", str(output), "decor" if model.decoration else "hangar"],
                        cwd=folder, capture_output=True, timeout=300, check=False,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError("Blender не завершил построение изображения за 5 минут") from exc
            if result.returncode or not output.is_file() or inspect_file(output).detected_format != "png":
                details = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"Blender не построил изображение:\n{details[-1800:]}")
            try:
                publish(output, target)
            except FileExistsError:
                pass  # Another instance published this preview while Blender was rendering.
        return target.read_bytes()


def describe_model(catalog, asset, tank, dvpl):
    casemate = False
    root = catalog.root
    other = catalog.companion(asset)
    geometry = asset if asset.format == "scg" else other
    scene = asset if asset.format == "sc2" else other
    lines = []
    if tank:
        lines.extend(filter(None, (tank.nation, f"ID: {tank.identifier}")))
    picture = b""
    if tank and tank.picture:
        try:
            picture = picture_preview(root, tank.picture, dvpl)
            if tank.portrait:
                lines.append("Изображение игрового облика")
        except (OSError, RuntimeError, ValueError):
            pass

    if geometry:
        try:
            source = input_path(root, Path(geometry.path))
            with prepared_copy(source, dvpl) as prepared:
                groups = [record for record in read_geometry_records(prepared)
                          if record.get("##name") == "PolygonGroup"]
            lines.append(f"Группы геометрии: {len(groups)}")
        except (OSError, RuntimeError, ValueError) as exc:
            lines.append(f"Геометрию пока не удалось прочитать: {exc}")

    if scene:
        try:
            source = input_path(root, Path(scene.path))
            with prepared_copy(source, dvpl) as prepared:
                model = load_scene(prepared)
            lods = sorted({batch.lod for entity in model.entities for batch in entity.batches if batch.lod >= 0})
            lines.append(f"Узлы сцены: {len(model.entities)}")
            if lods:
                lines.append("Уровни детализации: " + ", ".join(map(str, lods)))
            motions = sorted({Path(clip).name for entity in model.entities for clip in entity.motions})
            if motions:
                lines.append("Клипы: " + ", ".join(motions[:20]))
            if tank:
                try:
                    vehicle = find_vehicle(root, source, dvpl, tank.game_id)
                except (OSError, RuntimeError, ValueError):
                    vehicle = None
                if vehicle and vehicle.variants:
                    counts = Counter(variant.key for variant in vehicle.variants)
                    names = [variant.xml_key if counts[variant.key] > 1 else variant.key
                             for variant in vehicle.variants]
                    casemate = tank.kind == "ПТ-САУ" and has_casemate(model, vehicle)
                    part = "рубка" if casemate else "башня"
                    lines.append(f"Комплектации ({part} / орудие): " + ", ".join(names))
        except (OSError, RuntimeError, ValueError) as exc:
            lines.append(f"Сцену пока не удалось прочитать: {exc}")
    else:
        lines.append("Файл содержит геометрию. Соседняя сцена SC2 отсутствует.")
    if not geometry:
        lines.append("Соседняя геометрия SCG отсутствует. Просмотр в Blender для этой сцены пока недоступен.")
    lines.append(asset.path)
    return ModelPreview("\n".join(lines), picture, casemate)
