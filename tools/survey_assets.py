"""Probe a bounded sample of each format in each resource subtree."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from blitz_asset_studio.catalog import scan
from blitz_asset_studio.formats import inspect_file
from blitz_asset_studio.unpack import check_dvpl, output_path, prepared_copy, publish


def area(path):
    parts = Path(path).parts[:-1]
    if parts[:1] == ("Data",):
        depth = 3 if parts[1:2] in {("3d",), ("XML",), ("UI",), ("Gfx",)} else 2
        return "/".join(parts[:depth])
    return parts[0] if parts else "(корень клиента)"


def probe(root, asset, dvpl):
    source = root / asset.path
    result = {"path": asset.path, "packed": asset.packed}
    try:
        with (prepared_copy(source, dvpl) if asset.packed else nullcontext(source)) as copy:
            info = inspect_file(copy, source.name)
            result.update(signature=info.detected_format, version=info.version, size=info.size)
            with copy.open("rb") as stream:
                header = stream.read(24)
            result["header_hex"] = header.hex(" ")
            result["printable_prefix"] = "".join(chr(b) if 32 <= b < 127 else "." for b in header)
    except (OSError, RuntimeError, ValueError) as exc:
        result["error"] = str(exc)
    return result


def footer(root, asset):
    try:
        check_dvpl(root / asset.path)
    except (OSError, ValueError) as exc:
        return {"path": asset.path, "error": str(exc)}
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--dvpl", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--per-group", default=3, type=int, choices=range(1, 11))
    args = parser.parse_args()
    catalog = scan(args.root)
    grouped = defaultdict(list)
    for asset in catalog.assets:
        grouped[asset.format or "(без расширения)", area(asset.path)].append(asset)
    jobs = []
    report = {}
    for (fmt, subtree), assets in sorted(grouped.items()):
        by_size = sorted(assets, key=lambda a: a.size)
        amount = min(len(assets), args.per_group)
        indices = [round(index * (len(assets) - 1) / max(1, amount - 1)) for index in range(amount)]
        samples = [by_size[index] for index in indices]
        entry = {"files": len(assets), "dvpl": sum(asset.packed for asset in assets), "samples": []}
        report.setdefault(fmt, {})[subtree] = entry
        jobs.extend((asset, entry) for asset in samples)
    packed = [asset for asset in catalog.assets if asset.packed]
    with ThreadPoolExecutor(max_workers=8) as pool:
        probes = pool.map(lambda job: probe(catalog.root, job[0], args.dvpl), jobs)
        for (_, group), result in zip(jobs, probes):
            group["samples"].append(result)
        errors = [error for error in pool.map(lambda asset: footer(catalog.root, asset), packed) if error]
    signatures = Counter(
        sample.get("signature") or "(не распознана)"
        for entry in report.values() for subgroup in entry.values() for sample in subgroup["samples"]
    )
    summary = {"root": str(catalog.root), "inventory": catalog.inventory(), "groups": report,
               "samples": len(jobs), "signatures": dict(signatures), "checked_dvpl": len(packed),
               "footer_errors": errors}
    target = output_path(catalog.root, args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="blitz-survey-", dir=target.parent) as work:
        staging = Path(work) / "report.json"
        staging.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        publish(staging, target)
    print(f"{len(jobs)} samples in {len(grouped)} groups, {len(packed)} DVPL footers, {len(errors)} footer errors")


if __name__ == "__main__":
    main()
