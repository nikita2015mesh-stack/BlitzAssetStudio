"""Transcode media through an optional local FFmpeg installation."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .formats import inspect_file
from .pvr import write_pvr_png
from .unpack import input_path, output_path, prepared_copy, publish


IMAGE_INPUTS = {"dds", "png", "jpg", "webp", "tga", "bmp", "pvr"}
AUDIO_INPUTS = {"wav", "wave", "ogg", "mp3", "flac", "wem", "opus"}


def convert(root: Path, source: Path, destination: Path, dvpl: Path | None, ffmpeg=None,
            duration=None, image_size=None) -> Path:
    source = input_path(root, source)
    target = output_path(root, destination)
    suffix = target.suffix.casefold()
    with prepared_copy(source, dvpl) as prepared:
        fmt = inspect_file(prepared, source.name).format
        if suffix == ".png" and fmt in IMAGE_INPUTS:
            options = ["-frames:v", "1", "-threads", "1"]
            if image_size:
                width, height = image_size
                options += ["-vf", f"format=rgba,scale={width}:{height}:force_original_aspect_ratio=decrease,"
                            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x00000000"]
        elif suffix in {".wav", ".ogg"} and fmt in AUDIO_INPUTS:
            options = ["-map", "0:a:0", "-c:a", "pcm_s16le" if suffix == ".wav" else "libvorbis"]
            if duration is not None:
                options += ["-t", str(duration)]
        else:
            raise ValueError(f"Конвертация {fmt or '?'} → {suffix} не поддерживается")
        local_pvr = fmt == "pvr" and not image_size
        if not local_pvr:
            ffmpeg = str(ffmpeg.resolve()) if ffmpeg else shutil.which("ffmpeg")
            if not ffmpeg:
                raise ValueError("Установите FFmpeg и добавьте ffmpeg.exe в PATH")
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="blitz-", dir=target.parent) as folder_name:
            folder = Path(folder_name)
            # FFmpeg uses an extension as one of its input format hints.
            media_format = {"wave": "wav", "wem": "wav"}.get(fmt, fmt)
            output = folder / f"converted{suffix}"
            if local_pvr:
                write_pvr_png(prepared, output)
                publish(output, target)
                return target
            input_copy = folder / f"source.{media_format if fmt != 'pvr' else 'png'}"
            if fmt == "pvr":
                write_pvr_png(prepared, input_copy)
            else:
                shutil.copyfile(prepared, input_copy)
            try:
                result = subprocess.run(
                    [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-protocol_whitelist",
                     "file,pipe", "-i", str(input_copy),
                     *options, str(output)],
                    cwd=folder, capture_output=True, check=False, timeout=15 if image_size else 300,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("FFmpeg не завершил конвертацию за 5 минут") from exc
            expected = {".png": "png", ".wav": "wave", ".ogg": "ogg"}[suffix]
            if result.returncode or not output.is_file() or inspect_file(output).detected_format != expected:
                detail = result.stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"FFmpeg не смог декодировать файл: {detail or source.name}")
            publish(output, target)
    return target


def listen(root: Path, source: Path, dvpl: Path | None):
    import winsound

    with TemporaryDirectory(prefix="blitz-listen-") as folder:
        preview = convert(root, source, Path(folder) / "preview.wav", dvpl, duration=12)
        winsound.PlaySound(str(preview), winsound.SND_FILENAME | winsound.SND_NODEFAULT)

