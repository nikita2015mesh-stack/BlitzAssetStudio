"""Blender sidebar using the same catalog and preparation code as Windows."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bpy


from .camouflage import choices_for_asset, index_camouflages, read_camouflages
from .catalog import scan
from .formats import SCENES
from .geometry import import_prepared, import_scene_current, prepare_geometry
from .settings import load, save
from .tank_catalog import build_tank_index


_catalog = None
_camouflage_items = {}
_BASE_MODEL = ("BASE", "Базовая модель", "")


def scan_resources(root, dvpl):
    catalog = scan(root)
    try:
        skins = read_camouflages(catalog, dvpl)
        if skins:
            tanks, _ = build_tank_index(catalog, dvpl)
            index = index_camouflages(catalog, tanks, skins)
            from .camouflage import GROUPS
            items = {s.identifier: (s.identifier, GROUPS[s.group] + " · " + s.name, s.identifier)
                     for s in skins}
            choices = {}
            for tank in tanks.models:
                options = [_BASE_MODEL, *(items[s.identifier] for s in choices_for_asset(index, tank.scene))]
                choices[tank.scene.path] = choices[tank.geometry.path] = options
            return catalog, choices, ""
    except (OSError, RuntimeError, ValueError) as exc:
        return catalog, {}, f"Не удалось прочитать легендарные камуфляжи: {exc}"
    return catalog, {}, ""


def camouflage_items(_operator, context):
    if context is not None:
        settings = context.window_manager.blitz_options
        if 0 <= settings.active < len(settings.results):
            return _camouflage_items.get(settings.results[settings.active].path, [_BASE_MODEL])
    return [_BASE_MODEL]


def refresh_selection(settings, _context):
    settings.results.clear()
    settings.active = 0
    settings.result_count = 0
    if _catalog is not None and settings.game:
        if Path(bpy.path.abspath(settings.game)).resolve() != _catalog.root:
            return
        assets = [asset for asset in _catalog.search(settings.query) if asset.format in SCENES]
        settings.result_count = len(assets)
        for asset in assets[:150]:
            item = settings.results.add()
            item.name = asset.name
            item.path = asset.path


class BlitzResult(bpy.types.PropertyGroup):
    path: bpy.props.StringProperty()


class BlitzOptions(bpy.types.PropertyGroup):
    game: bpy.props.StringProperty(name="Папка игры", subtype="DIR_PATH", update=refresh_selection)
    dvpl: bpy.props.StringProperty(name="dvpl.exe", subtype="FILE_PATH")
    query: bpy.props.StringProperty(name="Поиск", update=refresh_selection)
    results: bpy.props.CollectionProperty(type=BlitzResult)
    active: bpy.props.IntProperty()
    result_count: bpy.props.IntProperty()
    busy: bpy.props.BoolProperty()
    textures: bpy.props.BoolProperty(name="Импорт текстур", default=True)
    animations: bpy.props.BoolProperty(name="Импорт анимаций")
    motion: bpy.props.StringProperty(name="Часть имени клипа")
    vehicle: bpy.props.BoolProperty(name="Управление танком")
    vehicle_variant: bpy.props.StringProperty(name="Башня/орудие", default="default")


class BLITZ_UL_results(bpy.types.UIList):
    def draw_item(self, _context, layout, _data, item, _icon, _active_data, _active_prop, _index):
        layout.label(text=item.name, icon="MESH_DATA")


class BLITZ_OT_scan(bpy.types.Operator):
    bl_idname = "blitz_assets.scan"
    bl_label = "Сканировать ресурсы"

    @classmethod
    def poll(cls, context):
        return not context.window_manager.blitz_options.busy

    def invoke(self, context, _event):
        settings = context.window_manager.blitz_options
        if not settings.game:
            self.report({"ERROR"}, "Выберите папку игры")
            return {"CANCELLED"}
        self.executor = ThreadPoolExecutor(max_workers=1)
        root = Path(bpy.path.abspath(settings.game))
        dvpl = Path(bpy.path.abspath(settings.dvpl)) if settings.dvpl else None
        self.future = self.executor.submit(scan_resources, root, dvpl)
        self.timer = context.window_manager.event_timer_add(0.25, window=context.window)
        context.window_manager.modal_handler_add(self)
        settings.busy = True
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER" or not self.future.done():
            return {"PASS_THROUGH"}
        self.cancel(context)
        try:
            result = self.future.result()
        except (OSError, ValueError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return self.show_results(context, result)

    def cancel(self, context):
        context.window_manager.event_timer_remove(self.timer)
        context.window_manager.blitz_options.busy = False
        self.executor.shutdown(wait=False, cancel_futures=True)

    def execute(self, context):
        settings = context.window_manager.blitz_options
        if not settings.game:
            self.report({"ERROR"}, "Выберите папку игры")
            return {"CANCELLED"}
        try:
            root = Path(bpy.path.abspath(settings.game))
            dvpl = Path(bpy.path.abspath(settings.dvpl)) if settings.dvpl else None
            return self.show_results(context, scan_resources(root, dvpl))
        except (OSError, ValueError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

    def show_results(self, context, result):
        global _catalog, _camouflage_items
        catalog, _camouflage_items, warning = result
        _catalog = catalog
        settings = context.window_manager.blitz_options
        refresh_selection(settings, context)
        disk = load()
        if disk.wg_blitz and Path(disk.wg_blitz).resolve() == catalog.root:
            disk.wg_blitz = str(catalog.root)
        else:
            disk.game = str(catalog.root)
        if settings.dvpl:
            disk.dvpl = bpy.path.abspath(settings.dvpl)
        try:
            save(disk)
        except OSError as exc:
            self.report({"WARNING"}, f"Настройки не сохранены: {exc}")
        if catalog.errors:
            self.report({"WARNING"}, f"Ошибок чтения при сканировании: {len(catalog.errors)}")
        if warning:
            self.report({"WARNING"}, warning)
        return {"FINISHED"}


class BLITZ_OT_load_settings(bpy.types.Operator):
    bl_idname = "blitz_assets.load_settings"
    bl_label = "Загрузить настройки"
    steam: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    def execute(self, context):
        disk = load()
        settings = context.window_manager.blitz_options
        settings.game = disk.wg_blitz if self.steam else disk.game
        settings.dvpl = disk.dvpl
        return {"FINISHED"}


class BLITZ_OT_import(bpy.types.Operator):
    bl_idname = "blitz_assets.import_geometry"
    bl_label = "Import SCG"
    bl_options = {"REGISTER", "UNDO"}
    structured: bpy.props.BoolProperty(options={"HIDDEN"})
    camouflage: bpy.props.EnumProperty(name="Модель", items=camouflage_items, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        settings = context.window_manager.blitz_options
        return not settings.busy and 0 <= settings.active < len(settings.results)

    def invoke(self, context, _event):
        settings = context.window_manager.blitz_options
        if self.structured and settings.results[settings.active].path in _camouflage_items:
            self.camouflage = "BASE"
            return context.window_manager.invoke_props_dialog(self, title="Выбор модели для Blender")
        return self.execute(context)

    def draw(self, _context):
        if self.structured:
            self.layout.prop(self, "camouflage")

    def execute(self, context):
        settings = context.window_manager.blitz_options
        root = Path(bpy.path.abspath(settings.game))
        dvpl = Path(bpy.path.abspath(settings.dvpl)) if settings.dvpl else None
        selection = settings.results[settings.active].path
        try:
            if self.structured:
                if settings.animations and not settings.motion.strip():
                    raise ValueError("Введите часть имени клипа из MotionComponent")
                if settings.vehicle and not settings.vehicle_variant.strip():
                    raise ValueError("Введите вариант в виде turret_XX/gun_XX или default")
                stats = import_scene_current(root, Path(selection), dvpl, settings.textures,
                                             settings.motion.strip() if settings.animations else "",
                                             settings.vehicle_variant.strip() if settings.vehicle else "",
                                             camouflage="" if self.camouflage == "BASE" else self.camouflage)
            else:
                with prepare_geometry(root, Path(selection), dvpl) as (path, label):
                    stats = import_prepared(path, label)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if scene := stats.get("scene"):
            if settings.textures and context.area and context.area.type == "VIEW_3D":
                from .blender_view import select_base_textures, textured_view

                select_base_textures()
                textured_view(context.area.spaces.active)
                if scene.get("camouflage", {}).get("pattern"):
                    context.area.spaces.active.shading.type = "MATERIAL"
            for warning in scene["warnings"][:5]:
                self.report({"WARNING"}, warning)
            self.report({"INFO"}, f"Узлов SC2: {scene['entities']}, пакетов геометрии: {scene['batches']}")
        else:
            self.report({"INFO"}, f"Импортировано объектов: {stats['objects']}")
        return {"FINISHED"}


class BLITZ_OT_pc_mesh(bpy.types.Operator):
    bl_idname = "blitz_assets.pc_mesh"
    bl_label = "Игры для ПК · открыть сетку"
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.primitives_processed;*.primitives;*.geometry;*.dynmodel", options={"HIDDEN"})

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from .blender_pc import build
        import struct

        path = Path(bpy.path.abspath(self.filepath))
        try:
            objects = build(path.read_bytes(), path.name if path.suffix.lower() in (".geometry", ".dynmodel") else path.stem)
        except (OSError, ValueError, struct.error, RuntimeError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Сеток: {len(objects)}")
        return {"FINISHED"}


class BLITZ_PT_assets(bpy.types.Panel):
    bl_idname = "BLITZ_PT_assets"
    bl_label = "Blitz Asset Studio"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Blitz"

    def draw(self, context):
        settings = context.window_manager.blitz_options
        layout = self.layout
        form = layout.column()
        form.enabled = not settings.busy
        form.prop(settings, "game")
        form.prop(settings, "dvpl")
        row = form.row(align=True)
        row.operator("blitz_assets.scan", icon="FILE_REFRESH")
        row.operator("blitz_assets.load_settings", text="Blitz").steam = False
        row.operator("blitz_assets.load_settings", text="WG Steam").steam = True
        if settings.busy:
            layout.label(text="Сканирование…", icon="TIME")
        form.prop(settings, "query", icon="VIEWZOOM")
        form.template_list("BLITZ_UL_results", "", settings, "results", settings, "active", rows=6)
        if settings.result_count > len(settings.results):
            form.label(text=f"Первые {len(settings.results)} из {settings.result_count}")
        if 0 <= settings.active < len(settings.results):
            form.label(text=settings.results[settings.active].path)
        form.prop(settings, "animations")
        if settings.animations:
            form.prop(settings, "motion")
        form.prop(settings, "vehicle")
        if settings.vehicle:
            form.prop(settings, "vehicle_variant")
        form.prop(settings, "textures")
        form.operator("blitz_assets.import_geometry", text="Импортировать сцену SC2", icon="OUTLINER").structured = True
        form.operator("blitz_assets.import_geometry", icon="IMPORT")
        form.separator()
        form.operator("blitz_assets.pc_mesh", icon="MESH_DATA")


CLASSES = (
    BlitzResult, BlitzOptions, BLITZ_UL_results, BLITZ_OT_scan,
    BLITZ_OT_load_settings, BLITZ_OT_import, BLITZ_OT_pc_mesh, BLITZ_PT_assets,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.blitz_options = bpy.props.PointerProperty(type=BlitzOptions)


def unregister():
    global _catalog, _camouflage_items
    _catalog = None
    _camouflage_items = {}
    del bpy.types.WindowManager.blitz_options
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

