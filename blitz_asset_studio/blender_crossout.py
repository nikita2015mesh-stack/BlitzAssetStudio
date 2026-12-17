"""Open a prepared Crossout geometry copy in a fresh Blender session."""
import sys
import bpy

if bpy.data.filepath:
    raise RuntimeError("Открывайте модель в новом сеансе Blender")
for obj in list(bpy.context.scene.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
bpy.ops.wm.obj_import(filepath=sys.argv[-1], forward_axis='NEGATIVE_Y', up_axis='Z')
for area in bpy.context.screen.areas if bpy.context.screen else ():
    if area.type == 'VIEW_3D':
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(area=area, region=region):
            bpy.ops.view3d.view_selected()
