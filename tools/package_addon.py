from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    root = Path(__file__).resolve().parents[1]
    target = root / "dist" / "blitz_asset_studio.zip"
    target.parent.mkdir(exist_ok=True)
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for file in sorted((root / "blitz_asset_studio").glob("*.py")):
            archive.write(file, file.relative_to(root).as_posix())
    with ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise RuntimeError(f"Недопустимый архив: {target}")
    print(target)


if __name__ == "__main__":
    main()
