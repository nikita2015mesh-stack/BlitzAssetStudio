"""Open a local catalog image in Blender's Image Editor."""

from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main():
    image_path, = sys.argv[sys.argv.index("--") + 1:]

    def open_in_window():
        window = next(iter(bpy.context.window_manager.windows), None)
        if window is None:
            return 0.1
        views = [area for area in window.screen.areas if area.type == "VIEW_3D"]
        if not views:
            return None
        area = max(views, key=lambda a: a.width * a.height)
        area.type = "IMAGE_EDITOR"
        area.spaces.active.image = bpy.data.images.load(image_path, check_existing=True)
        region = next(region for region in area.regions if region.type == "WINDOW")
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.image.view_all(fit_view=True)
        return None

    bpy.app.timers.register(open_in_window, first_interval=0.25)


if __name__ == "__main__":
    main()
