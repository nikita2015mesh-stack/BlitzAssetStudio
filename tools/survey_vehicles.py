"""Reproduce the installed-client XML/YAML component survey."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from blitz_asset_studio.formats import unpacked_name
from blitz_asset_studio.unpack import output_path, publish
from blitz_asset_studio.vehicle import find_vehicle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--dvpl", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    data = root if root.name.casefold() == "data" else root / "Data"
    parameters = data / "3d" / "Tanks" / "Parameters"
    sources = {}
    for path in sorted(parameters.glob("*/*.yaml*")):
        logical = path.with_name(unpacked_name(path.name)).as_posix().casefold()
        if logical.endswith(".yaml") and (logical not in sources or path.suffix.casefold() != ".dvpl"):
            sources[logical] = path
    target = output_path(root, args.out)

    def examine(source):
        relative = source.relative_to(root).as_posix()
        try:
            setup = find_vehicle(root, source, args.dvpl)
        except (OSError, RuntimeError, ValueError) as exc:
            return {"yaml": relative, "error": str(exc)}
        suspension = setup.suspension
        chains = {side: {key: len(rows) if rows is not None else None for key, rows in suspension.get(side, {}).items()}
                  for side in ("leftTrackChains", "rightTrackChains")}
        return {
            "yaml": relative, "xml": setup.xml.relative_to(root).as_posix(),
            "scene": setup.scene.relative_to(root).as_posix(), "extra_turret_slots": setup.extra_turret_slots,
            "variants": [{"key": v.key, "xml_key": v.xml_key, **asdict(v)} for v in setup.variants],
            "chassis_hull_offsets": setup.chassis_hull_offsets,
            "wheel_records": len(suspension["wheel_records_flags_and_values"])
            if "wheel_records_flags_and_values" in suspension else None,
            "chains": chains,
        }

    with ThreadPoolExecutor(max_workers=10) as pool:
        rows = list(pool.map(examine, sources.values()))
    metrics = Counter()
    deltas = []
    for row in rows:
        if "error" in row:
            metrics["unresolved"] += 1
            continue
        metrics["resolved_scene_and_xml"] += 1
        if row["extra_turret_slots"]:
            metrics["extra_turret_slots"] += 1
        if row["wheel_records"] is not None:
            metrics["suspension_wheel_arrays"] += 1
        if any(row["chains"].values()):
            metrics["suspension_track_arrays"] += 1
        for variant in row["variants"]:
            metrics["variants"] += 1
            for key in ("turret_collision_delta", "gun_collision_delta"):
                if variant[key] is not None:
                    deltas.append(variant[key])
    summary = {"files": len(rows), "metrics": dict(metrics), "comparable_pivots": len(deltas),
               "pivots_within_0_01": sum(value < 0.01 for value in deltas), "vehicles": rows}
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="blitz-survey-", dir=target.parent) as work:
        staged = Path(work) / "vehicles.json"
        staged.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        publish(staged, target)
    print(json.dumps({key: value for key, value in summary.items() if key != "vehicles"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
