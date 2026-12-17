"""Blender background step for the local layers viewer."""
from array import array
import base64
import json
from pathlib import Path
import sys


def main():
    import bpy
    groups = {}
    graph = bpy.context.evaluated_depsgraph_get()
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or not obj.visible_get():
            continue
        model = obj.evaluated_get(graph)
        mesh = model.data
        mesh.calc_loop_triangles()
        if not mesh.loop_triangles:
            continue
        label = obj.name
        points, indices = groups.setdefault(label, (array("f"), array("I")))
        offset = len(points) // 3
        matrix = model.matrix_world
        for vertex in mesh.vertices:
            points.extend(matrix @ vertex.co)
        for tri in mesh.loop_triangles:
            indices.extend(offset + i for i in tri.vertices)
    data = [[label, base64.b64encode(points).decode(), base64.b64encode(indices).decode()]
            for label, (points, indices) in groups.items()]
    with Path(sys.argv[-1]).open("x", encoding="utf8") as f:
        json.dump(data, f)


if __name__ == "__main__":
    main()
