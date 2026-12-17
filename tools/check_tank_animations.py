"""Inventory the animation choices offered for every tank in an installed client."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from uuid import uuid4

from blitz_asset_studio.catalog import scan
from blitz_asset_studio.model_preview import motion_choices
from blitz_asset_studio.tank_catalog import build_tank_index
from blitz_asset_studio.unpack import output_path, publish


def inventory(root, dvpl, workers):
    catalog = scan(root)
    if catalog.errors:
        raise RuntimeError("\n".join(catalog.errors))
    tanks, warning = build_tank_index(catalog, dvpl)
    if warning:
        print(warning, flush=True)
    ordered = sorted(tanks.models, key=lambda tank: (tank.nation, tank.name.casefold(), tank.identifier))

    def examine(tank):
        choices, warnings = motion_choices(catalog, tanks, tank, dvpl)
        return {
            "id": tank.identifier, "name": tank.name, "nation": tank.nation, "scene": tank.scene.path,
            "choices": [{"scene": choice.scene.path, "reference": choice.reference, "variant": choice.variant,
                         "aim_demo": choice.aim_demo}
                        for choice in choices],
            "warnings": warnings,
        }

    print(f"Моделей в каталоге: {len(ordered)}", flush=True)
    rows = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for row in pool.map(examine, ordered):
            rows.append(row)
            if len(rows) % 100 == 0:
                print(f"Проверены источники: {len(rows)} из {len(ordered)}", flush=True)
    return {"root": str(catalog.root), "dvpl": str(dvpl.resolve()), "tanks": rows}


def job_key(tank, choice):
    return tank, choice["scene"], choice["reference"], choice["variant"], bool(choice.get("aim_demo"))


def previous_results(destination):
    results = {}
    for folder in sorted(destination.glob("run-*"), key=lambda path: path.stat().st_mtime_ns):
        for journal in sorted(folder.glob("*.jsonl")):
            with journal.open(encoding="utf-8") as file:
                for line in file:
                    if line.endswith("\n"):
                        row = json.loads(line)
                        key = job_key(row["tank"], row["choice"])
                        if key not in results or row["ok"]:
                            results[key] = row["ok"]
    return results


def verification_jobs(report, results, retry=False, all_variants=False):
    for row in report["tanks"]:
        tank = row["scene"]
        if all_variants:
            for choice in row["choices"]:
                known = results.get(job_key(tank, choice))
                if known is None or retry and not known:
                    yield {"tank": tank, "choice": choice}
            continue
        tested_variant = any(c["variant"] and results.get(job_key(tank, c)) for c in row["choices"])
        if retry and not tested_variant:
            variants = [c for c in row["choices"] if c["variant"]]
            remaining = [c for c in variants if job_key(tank, c) not in results]
            variant = next(iter(remaining or variants), None)
        else:
            variant = next((c for c in row["choices"] if c["variant"]), None)
        for choice in row["choices"]:
            if choice["variant"] and (tested_variant or choice != variant):
                continue
            known = results.get(job_key(tank, choice))
            if known is None or retry and not known:
                yield {"tank": tank, "choice": choice}


def verify(report, blender, destination, workers, reuse=False, retry=False, all_variants=False):
    root = Path(report["root"])
    folder = output_path(root, destination / ("run-" + uuid4().hex))
    folder.mkdir(parents=True)
    worker = Path(__file__).with_name("check_tank_animations_blender.py").resolve()
    results = previous_results(destination) if reuse or retry else {}
    jobs = list(verification_jobs(report, results, retry, all_variants))
    batches = [jobs[start:start + 12] for start in range(0, len(jobs), 12)]
    print(f"{len(jobs)} сцен для Blender: {folder}", flush=True)

    def run(number, batch):
        source = folder / f"{number:04d}.json"
        result = source.with_suffix(".jsonl")
        source.write_text(json.dumps({**report, "tanks": [], "jobs": batch}, ensure_ascii=False), encoding="utf-8")
        with source.with_suffix(".log").open("wb") as stream:
            process = subprocess.run(
                [str(blender.resolve()), "--background", "--factory-startup", "--threads", "1",
                 "--python-exit-code", "1", "--python", str(worker), "--", str(source), str(result)],
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "OMP_NUM_THREADS": "1"},
                stdout=stream, stderr=subprocess.STDOUT, cwd=folder, timeout=600,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
            )
        return number, process.returncode

    failed = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(run, number, batch) for number, batch in enumerate(batches)]
        for done, future in enumerate(as_completed(futures), start=1):
            number, code = future.result()
            if code:
                failed.append(number)
                print(f"Пакет {number:04d}: Blender завершился с кодом {code}", flush=True)
            if done % 10 == 0 or done == len(batches):
                print(f"Обработаны пакеты Blender: {done} из {len(batches)}", flush=True)
    if failed:
        raise RuntimeError(f"Blender прервал пакеты: {', '.join(map(str, failed))}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--dvpl", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--verify", type=Path, help="инвентарь JSON для проверки сцен в Blender")
    parser.add_argument("--blender", type=Path)
    parser.add_argument("--reuse", action="store_true", help="продолжить проверку по журналам из --out")
    parser.add_argument("--retry", action="store_true", help="повторить ошибки и попробовать следующую комплектацию")
    parser.add_argument("--all-variants", action="store_true", help="проверить каждую комплектацию из меню")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    if args.verify:
        if not args.blender or not args.blender.is_file():
            parser.error("--verify requires a valid --blender")
        report = json.loads(args.verify.read_text(encoding="utf-8"))
        if Path(report["root"]) != root or Path(report["dvpl"]) != args.dvpl.resolve():
            parser.error("the inventory was created with a different client or DVPL tool")
        verify(report, args.blender, args.out, args.workers, args.reuse, args.retry, args.all_variants)
        return
    target = output_path(root, args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    results = inventory(root, args.dvpl, args.workers)
    with NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf-8") as file:
        staged = Path(file.name)
        json.dump(results, file, ensure_ascii=False, indent=2)
    try:
        publish(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    print(target)


if __name__ == "__main__":
    main()
