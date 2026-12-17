"""Blitz Asset Studio and its legacy Blender add-on entry point."""

bl_info = {
    "name": "Blitz Asset Studio",
    "version": (0, 4, 0),
    "blender": (5, 3, 0),
    "location": "3D View > Sidebar > Blitz",
    "description": "Catalog Tanks Blitz assets, import SCG and BigWorld meshes",
    "category": "Import-Export",
}


def register():
    from .blender_panel import register as register_panel

    register_panel()


def unregister():
    from .blender_panel import unregister as unregister_panel

    unregister_panel()

