"""Command-line entry point for cataloging, unpacking and Blender import."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .animation import describe_clip, read_clip
from .audio import bank_media, extract_bank
from .camouflage import list_camouflages
from .catalog import scan
from .formats import inspect_file
from .geometry import export_blend
from .media import convert
from .player import launch_player, prepare_playable
from .scene_model import describe_scene, load_scene
from .settings import load
from .unpack import input_path, output_path, prepared_copy, publish, unpack_batch
from .vehicle import find_vehicle


def options(argv=None):
    parser = argparse.ArgumentParser(prog="blitz_asset_studio")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("gui", help="Окно Blitz Asset Studio")
    pc = commands.add_parser("tanki", aliases=["wot", "korabli", "war-thunder"], help="Игры для ПК • каталог, копирование и Blender")
    pc.add_argument("root", type=Path)
    pc.add_argument("query", nargs="?", default="")
    pc.add_argument("--mode", choices=["tanks", "ships", "aircraft", "vehicles", "models", "files"], default="vehicles")
    pc.add_argument("--kind", default="", help="ЛТ, СТ, ТТ, ПТ-САУ или САУ")
    pc.add_argument("--nation", default="")
    pc.add_argument("--blender", type=Path)
    action = pc.add_mutually_exclusive_group()
    action.add_argument("--blend", type=Path)
    action.add_argument("--extract", type=Path)
    inventory = commands.add_parser("scan", help="Инвентаризация всех файлов")
    inventory.add_argument("root", type=Path)
    inventory.add_argument("--json", type=Path, help="Сохранить каталог и статистику")
    search = commands.add_parser("search", help="Поиск по пути и расширению")
    search.add_argument("root", type=Path)
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--ext", default="")
    search.add_argument("--nation", default="")
    search.add_argument("--category", default="all")
    analyze = commands.add_parser("inspect", help="Сигнатура и сведения о подготовленном файле")
    analyze.add_argument("root", type=Path)
    analyze.add_argument("source", type=Path)
    analyze.add_argument("--dvpl", type=Path)
    analyze.add_argument("--keys", action="store_true", help="Вывести все декодированные ключи ANIM")
    vehicle = commands.add_parser("inspect-vehicle", help="Связи и параметры машины из XML и YAML")
    vehicle.add_argument("root", type=Path)
    vehicle.add_argument("source", type=Path, help="Сцена SC2, геометрия SCG или файл Parameters/*.yaml")
    vehicle.add_argument("--dvpl", type=Path)
    camouflages = commands.add_parser("list-camouflages", help="Камуфляжи выбранного танка и общие узоры")
    camouflages.add_argument("root", type=Path)
    camouflages.add_argument("source", type=Path, help="Сцена танка SC2 или её геометрия SCG")
    camouflages.add_argument("--dvpl", type=Path)
    play = commands.add_parser("play", help="Открыть отдельный полигон Unity с выбранным танком")
    play.add_argument("root", type=Path)
    play.add_argument("source", type=Path)
    play.add_argument("--vehicle", default="default")
    play.add_argument("--dvpl", type=Path)
    play.add_argument("--blender", type=Path)
    play.add_argument("--unity", type=Path)
    unpack = commands.add_parser("unpack", help="Распаковать DVPL-файлы или папки")
    unpack.add_argument("root", type=Path)
    unpack.add_argument("sources", nargs="+", type=Path)
    unpack.add_argument("--out", type=Path, required=True)
    unpack.add_argument("--dvpl", type=Path)
    for name, help_text in (
        ("import-scg", "Сохранить исходные группы геометрии в новом .blend"),
        ("import-scene", "Собрать иерархию SC2 из групп SCG в новом .blend"),
    ):
        blender = commands.add_parser(name, help=help_text)
        blender.add_argument("root", type=Path)
        blender.add_argument("source", type=Path)
        blender.add_argument("--out", type=Path, required=True)
        blender.add_argument("--blender", type=Path)
        blender.add_argument("--dvpl", type=Path)
        if name == "import-scene":
            blender.add_argument("--no-textures", action="store_true")
            blender.add_argument("--motion", default="", help="Часть имени клипа из MotionComponent")
            blender.add_argument("--camouflage", default="", help="ID из list-camouflages")
            blender.add_argument("--vehicle", nargs="?", const="default", default="",
                                 help="Управление машиной. Вариант turret_XX/gun_XX или первый вариант XML")
    for name, help_text in (
        ("convert", "Конвертировать через FFmpeg в PNG, WAV или OGG"),
        ("extract-bnk", "Извлечь встроенные WEM в новую папку"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("root", type=Path)
        command.add_argument("source", type=Path)
        command.add_argument("--out", type=Path, required=True)
        command.add_argument("--dvpl", type=Path)
        if name == "convert":
            command.add_argument("--ffmpeg", type=Path)
    return parser.parse_args(argv)


def report(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def run(args) -> int:
    if args.command == "gui":
        from .desktop import main

        main()
        return 0
    root = args.root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Ожидалась папка: {root}")
    if args.command in ("tanki", "wot", "korabli", "war-thunder"):
        from .pc import Catalog, Tank, WorldOfTanks
        from .korabli import Ships
        from .war_thunder import WarThunder
        catalog = {"tanki": Catalog, "wot": WorldOfTanks, "korabli": Ships, "war-thunder": WarThunder}[args.command](root)
        for warning in catalog.warnings:
            print(warning, file=sys.stderr)
        mode = {"tanks": "Техника", "ships": "Техника", "aircraft": "Техника", "vehicles": "Техника", "models": "Модели", "files": "Файлы"}[args.mode]
        if args.command == "war-thunder" and not args.kind:
            args.kind = {"tanks": "Танки", "ships": "Корабли", "aircraft": "Самолёты"}.get(args.mode, "")
        rows = list(catalog.search(args.query, mode, args.kind, args.nation))
        if args.blend or args.extract:
            exact = [r for r in rows if r.key.casefold() == args.query.casefold()
                     or isinstance(r, Tank) and r.code.casefold() == args.query.casefold()]
            if len(exact or rows) != 1:
                raise ValueError(f"Уточните запрос до одного результата. Найдено {len(rows)}")
            row = (exact or rows)[0]
            if args.extract:
                if isinstance(row, Tank):
                    raise ValueError("Для копирования выберите файл через --mode files")
                print(catalog.extract(row, args.extract))
            else:
                print(catalog.export(row, args.blender or load().blender, args.blend))
        else:
            for row in rows:
                print(row.key, row.name if isinstance(row, Tank) else row.size,
                      f"{row.kind} {row.level} {catalog.countries[row.nation]}" if isinstance(row, Tank) else "", sep="\t")
        return 0
    if args.command in {"scan", "search"}:
        catalog = scan(root)
        if args.command == "search":
            for asset in catalog.search(args.query, args.ext, args.category, args.nation):
                print(asset.path)
        else:
            if args.json:
                target = output_path(root, args.json)
                target.parent.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(prefix="blitz-", dir=target.parent) as folder:
                    staged = Path(folder) / "catalog.json"
                    staged.write_text(report(catalog.export()) + "\n", encoding="utf-8")
                    publish(staged, target)
            print(report(catalog.inventory()))
        return 0
    settings = load()
    dvpl = args.dvpl or (Path(settings.dvpl) if settings.dvpl else None)
    if args.command == "list-camouflages":
        print(report([asdict(skin) for skin in list_camouflages(root, args.source, dvpl)]))
        return 0
    if args.command == "inspect-vehicle":
        setup = find_vehicle(root, args.source, dvpl)
        details = asdict(setup)
        for key in ("yaml", "xml", "scene"):
            details[key] = details[key].relative_to(root).as_posix()
        for raw, variant in zip(details["variants"], setup.variants):
            raw["key"] = variant.key
            raw["xml_key"] = variant.xml_key
        print(report(details))
        return 0
    if args.command == "inspect":
        source = input_path(root, args.source)
        with prepared_copy(source, dvpl) as prepared:
            info = inspect_file(prepared, source.name)
            details = asdict(info)
            if info.detected_format == "bnk":
                details["embedded_media"] = [asdict(entry) for entry in bank_media(prepared)]
            if info.detected_format in {"sc2", "anim"}:
                try:
                    if info.detected_format == "sc2":
                        details["scene"] = describe_scene(load_scene(prepared), root, source)
                    else:
                        details["clip"] = describe_clip(read_clip(prepared), args.keys)
                except ValueError as exc:
                    details["analysis_error"] = str(exc)
            print(report(details))
        return 0
    if args.command == "unpack":
        sources = set()
        for source in args.sources:
            path = (root / source).resolve(strict=True)
            if not path.is_relative_to(root):
                raise ValueError(f"Путь должен находиться в выбранной папке: {path}")
            if path.is_dir():
                sources.update(path / asset.path for asset in scan(path).assets if asset.packed)
            else:
                sources.add(path)
        if not sources:
            raise ValueError("Нет файлов DVPL для распаковки")
        outputs, errors = unpack_batch(root, sorted(sources), args.out, dvpl)
        print(report({"files": [str(path) for path in outputs], "errors": errors}))
        return bool(errors)
    if args.command == "convert":
        print(convert(root, args.source, args.out, dvpl, args.ffmpeg))
        return 0
    if args.command == "extract-bnk":
        outputs = extract_bank(root, args.source, args.out, dvpl)
        print(report({"files": [str(path) for path in outputs]}))
        return 0
    blender = args.blender or (Path(settings.blender) if settings.blender else None)
    if blender is None:
        raise ValueError("Укажите blender.exe параметром --blender")
    if args.command == "play":
        executable, data, _, warning = prepare_playable(root, args.source, dvpl, blender, args.vehicle, args.unity)
        if warning:
            print(warning, file=sys.stderr)
        launch_player(executable, data)
        print(data)
        return 0
    print(report(export_blend(root, args.source, dvpl, blender, args.out,
                             structured=args.command == "import-scene",
                             textures=not getattr(args, "no_textures", False),
                             motion=getattr(args, "motion", ""),
                             vehicle_variant=getattr(args, "vehicle", ""),
                             camouflage=getattr(args, "camouflage", ""))))
    return 0


def main(argv=None) -> int:
    try:
        return run(options(argv))
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

