"""Reproduce the full ANIM header and keyframe survey."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from blitz_asset_studio.animation import read_clip
from blitz_asset_studio.catalog import scan
from blitz_asset_studio.formats import inspect_file
from blitz_asset_studio.unpack import output_path, prepared_copy, publish


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--dvpl", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    catalog = scan(args.root)
    target = output_path(catalog.root, args.out)

    def examine(asset):
        source = catalog.root / asset.path
        row = {"path": asset.path, "version": None}
        try:
            with prepared_copy(source, args.dvpl) as prepared:
                row["version"] = inspect_file(prepared, source.name).version
                clip = read_clip(prepared)
                row.update(seconds=clip.seconds, tracks=len(clip.tracks), events=clip.event_count,
                           unparsed_event_bytes=clip.event_bytes, unordered_channels=sum(
                               not channel.ordered for track in clip.tracks for channel in track.channels
                           ))
        except (OSError, ValueError, RuntimeError) as exc:
            row["error"] = str(exc)
        return row

    with ThreadPoolExecutor(max_workers=10) as pool:
        rows = list(pool.map(examine, catalog.search(fmt="anim")))
    counts = Counter(f"DVAF{row['version']} " + ("ошибка" if "error" in row else "прочитан") for row in rows)
    summary = {"root": str(catalog.root), "counts": dict(counts), "files": rows}
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="blitz-survey-", dir=target.parent) as work:
        staged = Path(work) / "animation.json"
        staged.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        publish(staged, target)
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == "__main__":
    main()
