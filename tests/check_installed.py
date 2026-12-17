"""Exercise the initial workflow with the user's own game and tools."""

import argparse
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import wave

from blitz_asset_studio.audio import extract_bank
from blitz_asset_studio.catalog import scan
from blitz_asset_studio.formats import inspect_file
from blitz_asset_studio.geometry import export_blend, inspect_motion_references
from blitz_asset_studio.media import convert
from blitz_asset_studio.unpack import unpack_batch


MODELS = [
    "Data/3d/Tanks/German/G167_Tiger_Maus.scg.dvpl",
    "Data/3d/Tanks/German/G181_StuG_Maus.sc2.dvpl",
    "Data/3d/Tanks/German/Grille_15_L63.scg.dvpl",
    "Data/3d/Tanks/European/Cz02_T50.scg.dvpl",
]


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("game", "blender", "dvpl"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    parser.add_argument("--plain-scg", type=Path)
    args = parser.parse_args()
    root = args.game.resolve(strict=True)
    catalog = scan(root)
    report = catalog.inventory()
    assert not report["errors"]
    assert report["files"] >= report["dvpl"] > 0
    print(f"Inventory: {report['files']} files, {len(report['formats'])} format groups")

    with TemporaryDirectory(prefix="blitz-real-") as work:
        out = Path(work)
        paths = {Path(p) for p in MODELS}
        paths.add(Path(MODELS[1].replace(".sc2", ".scg")))
        hashes = {path: digest(root / path) for path in paths}
        outputs, errors = unpack_batch(root, sorted(paths), out / "unpacked", args.dvpl)
        assert not errors, errors
        assert len(outputs) == len(paths)
        assert {inspect_file(path).detected_format for path in outputs} == {"scg", "sc2"}
        cases = [(root, Path(path)) for path in MODELS]
        if args.plain_scg:
            path = args.plain_scg.resolve(strict=True)
            cases.append((path.parent, path))
        for src_root, source in cases:
            label = source.name.split(".", 1)[0]
            destination = out / (label + ".blend")
            metrics = export_blend(src_root, source, args.dvpl, args.blender, destination)
            assert metrics["objects"] and metrics["vertices"] and metrics["faces"], metrics
            assert destination.stat().st_size > 0
            print(f"{label}: {metrics}")
        assert {path: digest(root / path) for path in paths} == hashes
        print("Originals: SHA-256 unchanged")

        model = Path(MODELS[0])
        structured = export_blend(root, model, args.dvpl, args.blender, out / "tiger-scene.blend", structured=True)
        assert structured["scene"]["unique_groups"] == 78
        assert structured["scene"]["batches"] == 78
        assert structured["scene"]["uv_meshes"] == 78
        assert structured["scene"]["packed_textures"] == 4
        print(f"Structured Tiger Maus: {structured['scene']}")

        map_scene = Path("Data/3d/Maps/06_rudniki_rd/06_rudniki_rd.sc2.dvpl")
        map_preview = out / "rudniki-preview.blend"
        preview = export_blend(root, map_scene, args.dvpl, args.blender, map_preview,
                               structured=True, preview=True)
        assert preview["scene"]["entities"] > 0 and preview["scene"]["batches"] > 0, preview
        assert map_preview.stat().st_size > 0
        print(f"Structured Rudniki preview: {preview['scene']['entities']} entities, "
              f"{preview['scene']['batches']} render batches")

        scene = Path("Data/3d/Tanks/Customization/Skin_G167_Tiger_Maus_turret_01.sc2.dvpl")
        options = inspect_motion_references(root, scene, args.dvpl)
        clips = {Path(ref).stem.removeprefix("Skin_G167_Tiger_Maus_spider_legs_"): error
                 for ref, error in options.items()}
        assert clips.keys() == {"idle", "kill", "onshoot", "start_battle"}
        assert {name for name, error in clips.items() if error is None} == {"kill", "onshoot"}
        assert all("Цели клипа отсутствуют в скелете" in clips[name] for name in ("idle", "start_battle"))
        assert inspect_motion_references(root, scene.with_name(scene.name.replace(".sc2", ".scg")),
                                         args.dvpl) == options
        assert not inspect_motion_references(root, model, args.dvpl)
        motion, = (ref for ref, error in options.items() if error is None and ref.endswith("_onshoot.anim"))
        animated = out / "tiger-motion.blend"
        result = export_blend(root, scene, args.dvpl, args.blender, animated, structured=True, motion=motion)
        clip, = result["scene"]["animations"]
        assert (clip["bones"], clip["sampled_frames"], clip["seconds"]) == (19, 31, 1.0)
        test = Path(__file__).with_name("check_motion.py").resolve()
        subprocess.run([str(args.blender.resolve()), "--background", str(animated),
                        "--python-exit-code", "1", "--python", str(test)], check=True)

        vehicle_cases = [(Path(MODELS[0]), "turret_01/gun_01"),
                         (Path("Data/3d/Tanks/Parameters/european/Cz02_T50.yaml.dvpl"), "turret_02/gun_06")]
        for index, (source, variant) in enumerate(vehicle_cases):
            output = out / f"vehicle-{index}.blend"
            original_hash = digest(root / source)
            assembled = export_blend(root, source, args.dvpl, args.blender, output, vehicle_variant=variant)
            assert digest(root / source) == original_hash
            summary = assembled["scene"]["vehicle"]
            assert summary["variant"] == variant and summary["gun_collision_delta"] < 0.01
            test = Path(__file__).with_name("check_vehicle.py").resolve()
            subprocess.run([str(args.blender.resolve()), "--background", str(output),
                            "--python-exit-code", "1", "--python", str(test), "--", variant], check=True)

        bank = Path("Data/WwiseSound/common/ability_halloween_2018.bnk.dvpl")
        outputs = extract_bank(root, bank, out / "bank", args.dvpl)
        assert len(outputs) == 13 and all(inspect_file(path).detected_format == "wave" for path in outputs)
        print(f"Wwise test bank: {len(outputs)} embedded WEM")
        if shutil.which("ffmpeg"):
            dds = Path("Data/3d/FX/tanksFx/blinn1SG_Base_Color.dx11.dds.dvpl")
            converted = convert(root, dds, out / "texture.png", args.dvpl)
            assert inspect_file(converted).detected_format == "png"
            audio_inputs = out / "pcm"
            audio_inputs.mkdir()
            with wave.open(str(audio_inputs / "signal.wav"), "wb") as stream:
                stream.setparams((1, 2, 8000, 800, "NONE", "not compressed"))
                stream.writeframes(bytes(1600))
            ogg = convert(audio_inputs, Path("signal.wav"), out / "encoded/signal.ogg", None)
            wav = convert(ogg.parent, ogg, out / "decoded.wav", None)
            assert inspect_file(ogg).detected_format == "ogg"
            with wave.open(str(wav), "rb") as stream:
                assert stream.getnframes() > 0
            print("FFmpeg: live DDS → PNG, fixture WAV → OGG → WAV")


if __name__ == "__main__":
    main()
