"""Prepare SCG geometry and reuse the operator installed with io_scene_dava."""

from contextlib import contextmanager, ExitStack
from dataclasses import asdict
from pathlib import Path
import json
import os
import subprocess
from tempfile import TemporaryDirectory

from .animation import read_clip, skeletal_channels
from .camouflage import select_camouflage
from .formats import FormatHandlers, extension, inspect_file, unpacked_name
from .scene_model import companion, load_scene, resolve_reference
from .unpack import input_path, output_path, prepared_copy, publish
from .vehicle import find_vehicle


@contextmanager
def prepare_geometry(root: Path, source: Path, dvpl: Path | None):
    source = input_path(root, source)
    logical = Path(unpacked_name(source.name))
    if extension(logical.name) == "sc2":
        neighbor = companion(source, ".scg")
        if neighbor is None:
            raise ValueError(f"У сцены {logical.name} нет соседнего SCG с тем же именем")
        source = input_path(root, neighbor)
        logical = Path(unpacked_name(source.name))
    with prepared_copy(source, dvpl) as path:
        info = inspect_file(path, source.name)
        if info.detected_format != "scg":
            raise ValueError(f"Сигнатура SCPG отсутствует: {source.name}")
        yield path, logical.stem


def ensure_dava():
    import bpy

    operator = bpy.ops.import_scene.scg
    try:
        operator.get_rna_type()
    except KeyError:
        try:
            bpy.ops.preferences.addon_enable(module="io_scene_dava")
            operator.get_rna_type()
        except (RuntimeError, KeyError) as exc:
            raise RuntimeError("Установите io_scene_dava в Blender и включите дополнение DAVA") from exc
    return operator


def import_prepared(path: Path, label: str, scene_path=None, source=None, root=None, dvpl=None,
                    textures=True, motion="", vehicle_setup=None, vehicle_variant="", aim_demo=False,
                    camouflage=None, complete_materials=False) -> dict:
    import bpy

    operator = ensure_dava()
    before = {item.as_pointer() for item in bpy.data.objects}
    collections_before = {item.as_pointer() for item in bpy.data.collections}
    meshes_before = {item.as_pointer() for item in bpy.data.meshes}
    materials_before = {item.as_pointer() for item in bpy.data.materials}
    images_before = {item.as_pointer() for item in bpy.data.images}
    armatures_before = {item.as_pointer() for item in bpy.data.armatures}
    actions_before = {item.as_pointer() for item in bpy.data.actions}
    try:
        handlers = FormatHandlers()
        handlers.register("scg", lambda path, _info: operator(filepath=str(path)))
        result = handlers.dispatch(path, inspect_file(path))
        new_objects = [item for item in bpy.data.objects if item.as_pointer() not in before]
        new_collections = [
            item for item in bpy.data.collections if item.as_pointer() not in collections_before
        ]
        meshes = [item.data for item in new_objects if item.type == "MESH"]
        counts = {
            "objects": len(meshes),
            "vertices": sum(len(mesh.vertices) for mesh in meshes),
            "faces": sum(len(mesh.polygons) for mesh in meshes),
            "edges": sum(len(mesh.edges) for mesh in meshes),
        }
        if "FINISHED" not in result or not counts["vertices"] or not counts["edges"]:
            raise RuntimeError("Импортёр DAVA не создал геометрию")
        for collection in new_collections:
            collection.name = label
        if scene_path is not None:
            from .blender_scene import rebuild_scene

            if len(new_collections) != 1:
                raise RuntimeError("Импортёр DAVA должен создать одну коллекцию геометрии")
            counts["scene"] = rebuild_scene(
                path, load_scene(scene_path), source, root, dvpl, new_objects, new_collections[0], textures, motion,
                vehicle_setup, vehicle_variant, aim_demo, camouflage, complete_materials,
            )
        return counts
    except Exception:
        for item in list(bpy.data.objects):
            if item.as_pointer() not in before:
                bpy.data.objects.remove(item, do_unlink=True)
        for item in list(bpy.data.collections):
            if item.as_pointer() not in collections_before:
                bpy.data.collections.remove(item)
        for item in list(bpy.data.meshes):
            if item.as_pointer() not in meshes_before and not item.users:
                bpy.data.meshes.remove(item)
        for datablocks, pointers in (
            (bpy.data.materials, materials_before), (bpy.data.images, images_before),
            (bpy.data.armatures, armatures_before), (bpy.data.actions, actions_before),
        ):
            for item in list(datablocks):
                if item.as_pointer() not in pointers and not item.users:
                    datablocks.remove(item)
        raise


def scene_source(root, source):
    source = input_path(root, source)
    if extension(unpacked_name(source.name)) == "sc2":
        return source
    neighbor = companion(source, ".sc2")
    if neighbor is None:
        raise ValueError(f"У {source.name} нет соседнего SC2 с тем же именем")
    return input_path(root, neighbor)


def inspect_motion_references(root, source, dvpl):
    """Map each SC2 motion reference to a compatibility error or None."""
    original = scene_source(root, source)
    with prepared_copy(original, dvpl) as sc2:
        scene = load_scene(sc2)
    owners = {}
    for entity in scene.entities:
        for ref in dict.fromkeys(entity.motions):
            owners.setdefault(ref, []).append(entity)
    options = {}
    for ref in sorted(owners, key=lambda ref: (ref.casefold(), ref)):
        try:
            path = resolve_reference(root, original, ref)
            if path is None:
                raise ValueError("Файл клипа не найден")
            with prepared_copy(path, dvpl) as prepared:
                clip = read_clip(prepared)
            for entity in owners[ref]:
                if not entity.has_skinned_mesh:
                    raise ValueError(f"Для {entity.name} нет подтверждённого скелета и палитры меша")
                skeletal_channels(clip, {joint.uid for joint in entity.joints})
        except (OSError, RuntimeError, ValueError) as exc:
            options[ref] = str(exc)
        else:
            options[ref] = None
    return options


def import_scene_current(root, source, dvpl, textures=True, motion="", vehicle_variant="", aim_demo=False,
                         camouflage=""):
    setup = find_vehicle(root, source, dvpl) if vehicle_variant else None
    if setup is not None:
        source = setup.scene
    original = scene_source(root, source)
    skin = select_camouflage(root, original, dvpl, camouflage) if camouflage else None
    with prepare_geometry(root, source, dvpl) as (geometry, name), prepared_copy(original, dvpl) as sc2:
        return import_prepared(geometry, name, sc2, original, root, dvpl, textures, motion, setup, vehicle_variant,
                               aim_demo, skin, complete_materials=textures)


def export_blend(
    root: Path, source: Path, dvpl: Path | None, blender: Path, destination: Path,
    structured=False, textures=True, motion="", vehicle_variant="", preview=False, aim_demo=False, camouflage="",
    complete_materials=False,
) -> dict:
    if not blender.is_file():
        raise ValueError(f"Укажите путь к blender.exe: {blender}")
    if destination.suffix.casefold() != ".blend":
        raise ValueError("Выберите файл результата с расширением .blend")
    destination = output_path(root, destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).with_name("blender_worker.py")
    setup = find_vehicle(root, source, dvpl) if vehicle_variant else None
    if setup is not None:
        setup.select(vehicle_variant)
        source = setup.scene
        structured = True
    structured = structured or bool(camouflage)
    with ExitStack() as stack:
        geometry, name = stack.enter_context(prepare_geometry(root, source, dvpl))
        scene = None
        if structured:
            original = scene_source(root, source)
            sc2 = stack.enter_context(prepared_copy(original, dvpl))
            scene = {
                "scene_path": str(sc2), "source": str(original), "root": str(root.resolve()),
                "dvpl": str(dvpl.resolve()) if dvpl else None, "textures": textures, "motion": motion,
                "vehicle_yaml": str(setup.yaml) if setup else "", "vehicle_variant": vehicle_variant,
                "aim_demo": aim_demo, "complete_materials": bool(complete_materials and textures),
            }
            if camouflage:
                scene["camouflage"] = asdict(select_camouflage(root, original, dvpl, camouflage))
        with TemporaryDirectory(prefix="blitz-", dir=destination.parent) as folder:
            staged = Path(folder) / "scene.blend"
            receipt = Path(folder) / "geometry.json"
            request = Path(folder) / "import.json"
            request.write_text(json.dumps({
                "geometry": str(geometry), "label": name, "destination": str(staged),
                "receipt": str(receipt), "preview": preview, "scene": scene,
            }), encoding="utf-8")
            try:
                result = subprocess.run(
                    [str(blender.resolve()), "--background", "--factory-startup",
                     "--python-exit-code", "1", "--python", str(script.resolve()), "--", str(request)],
                    cwd=folder, capture_output=True, check=False, timeout=600,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Blender не завершил импорт за 10 минут") from exc
            counts = (json.loads(receipt.read_text(encoding="utf-8"))
                      if not result.returncode and receipt.is_file() else None)
            if counts and "error" in counts:
                raise ValueError(counts["error"])
            if result.returncode or not staged.is_file() or counts is None:
                logs = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"Ошибка Blender ({result.returncode}): {logs[-3500:]}")
            publish(staged, destination)
    return counts

