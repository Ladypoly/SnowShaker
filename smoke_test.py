"""Verify the installed ZIP in a clean Blender 5.3 session."""

import importlib
from sys import modules
from collections import Counter
from math import radians
from types import SimpleNamespace

import addon_utils
import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree


MODULE = "bl_ext.user_default.snow_shaker"
assert bpy.app.version[:2] == (5, 3), bpy.app.version_string
assert addon_utils.enable(MODULE, default_set=False, persistent=True)
addon = importlib.import_module(MODULE)
addon_utils.disable(MODULE, default_set=False)
del addon.snow.fill_supported_gaps
del modules[MODULE]
assert addon_utils.enable(MODULE, default_set=False, persistent=True)
addon = importlib.import_module(MODULE)
snow = addon.snow
assert callable(snow.fill_supported_gaps), "Reinstall reused the stale snow module"
print("Add-on re-enable refreshed the cached snow module")
center = addon.live.fit_patch_center(Vector((-3, 2, 1)), Vector((2, 0, 0)), 4.0, 0.8, 0.12)
assert abs(center.x - 1.47) < 1e-5 and abs(center.y - 0.53) < 1e-5 and abs(center.z - 0.8) < 1e-5


def slab(name, x, y, z, width, length):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, z - 0.1))
    obj = bpy.context.object
    obj.name = name
    obj.scale = width, length, 0.2
    return obj


def assert_manifold(mesh):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        assert bm.faces and all(e.is_manifold and e.is_contiguous for e in bm.edges)
        assert all(v.is_manifold for v in bm.verts)
    finally:
        bm.free()


def connected_parts(mesh):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        remaining = set(bm.verts)
        count = 0
        while remaining:
            count += 1
            visit = [remaining.pop()]
            while visit:
                vert = visit.pop()
                for edge in vert.link_edges:
                    other = edge.other_vert(vert)
                    if other in remaining:
                        remaining.remove(other)
                        visit.append(other)
        return count
    finally:
        bm.free()


assert bpy.ops.object.select_all(action='SELECT') == {'FINISHED'}
assert bpy.ops.object.delete() == {'FINISHED'}
context = bpy.context
settings = SimpleNamespace(cell=0.15, depth=0.12, coverage=1, slope=radians(60), reach=radians(52), seed=1)
floor = slab("Ground", 0, 0, 0, 8, 8)
slab("Roof", 0, 0, 2, 6, 6)
slab("Lower branch", 2.8, 0, 1, 0.8, 1.5)
slab("Upper branch", 2.8, 0, 3, 0.65, 1.1)
hidden = slab("Hidden", 0, 0, 20, 2, 2)
hidden.hide_set(True)
mirrored = slab("Mirrored", -2, -2, 3.5, 0.5, 0.5)
mirrored.scale.x *= -1

template = bpy.data.collections.new("Branch Template")
twig = slab("Twig Source", 0, 0, 0, 0.7, 0.9)
for collection in list(twig.users_collection):
    collection.objects.unlink(twig)
template.objects.link(twig)
instance = bpy.data.objects.new("Instanced Twig", None)
context.collection.objects.link(instance)
instance.instance_type = 'COLLECTION'
instance.instance_collection = template
instance.location = (1.3, 1.3, 3.7)
context.view_layer.update()

tree, bounds = snow.scene_geometry(context, False)
assert abs(max(box[5] for box in bounds) - 3.7) < 0.01
columns = snow.scene_columns(bounds, settings.cell)
hits = snow.sample_snow(tree, bounds, columns, settings.cell, 1, settings.slope, settings.reach, settings.seed)
assert [round(hit.z, 1) for hit in hits[0, 0]] == [2.0], "Ground under the middle of the roof should be clear"
assert 3.7 in {round(hit.z, 1) for layers in hits.values() for hit in layers}, "Collection instance was missed"
assert 3.5 in {round(hit.z, 1) for layers in hits.values() for hit in layers}, "Mirrored mesh was missed"
assert any(len(layers) > 1 for layers in hits.values()), "Expected snow on overlapping reachable layers"
assert not snow.sample_snow(tree, bounds, columns, settings.cell, 0, settings.slope, settings.reach, settings.seed)

fall = addon.Snowfall(tree, settings.cell, 0.45, 1.8, 1, settings.slope, settings.seed)
fall.emit(Vector((0, 0, 2)), 200)
initial_heights = [flake.position.z for flake in fall.flakes]
fall.step(1 / 30)
assert not fall.hits and all(flake.position.z < z for flake, z in zip(fall.flakes, initial_heights, strict=True))
for _ in range(100):
    fall.step(1 / 30)
assert not fall.flakes and fall.hit_count > 15
assert all(abs(hit.z - 2) < 0.01 for layers in fall.hits.values() for hit in layers)
assert any(hit.amount > 1 for layers in fall.hits.values() for hit in layers)
simulated = addon.preview_from_hits(context, fall.hits, settings.cell, settings.depth, settings.seed)
assert_manifold(simulated.data)
print("Snowfall gravity, roof collisions, and local accumulation passed")

assert not bpy.ops.snow_shaker.shake_scene.poll(), "Cover Selected should skip selected snow previews"
simulated.select_set(False)
assert not bpy.ops.snow_shaker.shake_scene.poll()
floor.select_set(True)
context.view_layer.objects.active = floor
assert bpy.ops.snow_shaker.shake_scene() == {'FINISHED'}
preview = context.active_object
assert preview.name.startswith("Snow Preview")
assert_manifold(preview.data)
covered = snow.load_hits(preview[snow.PREVIEW])
assert all(abs(hit.z) < 0.01 for layers in covered.values() for hit in layers), "Unselected objects should not receive snow"
assert floor.data.polygons and snow.PREVIEW not in floor
print("Cover Selected, layered exposure, visibility, instancing, mirroring, and watertight preview passed")

for obj in context.selected_objects:
    obj.select_set(False)
floor.select_set(True)
brush_tree, brush_bounds = snow.scene_geometry(context, True)
assert len(brush_bounds) == 1
stamps = [Vector((-0.5, 0, 0)), Vector((0, 0, 0)), Vector((0.5, 0, 0))]
brushed = addon.create_preview(context, brush_tree, brush_bounds,
                              snow.brush_columns(stamps, 0.9, settings.cell), settings.cell, settings.depth)
assert max(v.co.z for v in brushed.data.vertices) < 0.2
assert max(v.co.y for v in brushed.data.vertices) < 1.15
shovel = type("ShovelHarness", (), {"report": lambda *_: None})()
addon.SNOWSHAKER_OT_shovel_snow.prepare(shovel, context)
shovel._stamps = [Vector((0, 0, 0.11))]
shovel._radius = 0.34
addon.SNOWSHAKER_OT_shovel_snow.finish(shovel, context)
state = snow.load_hits(brushed[snow.PREVIEW])
assert state[0, 0][0].amount == 0
assert any(hit.amount > 1 for layers in state.values() for hit in layers)
assert min(v.co.xy.length for v in brushed.data.vertices) > 0.16
assert_manifold(brushed.data)
print("Selected-only brush and shovel clearing, banks, and closed shell passed")

rail = {(i, 0): [snow.Hit(0, 0, 0, 1)] for i in range(5)}
rail[0, 0].append(snow.Hit(1.0, 0, 0, 1))
rail[1, 0].append(snow.Hit(1.0, 0, 0, 1))
rail[8, 0] = [snow.Hit(0, 0, 0, 1)]
legacy = addon.preview_from_hits(context, rail, settings.cell, settings.depth, settings.seed, min_patch=1)
del legacy[snow.PREVIEW]["min_patch"]
del legacy[snow.PREVIEW]["hidden"]
assert bpy.ops.snow_shaker.clean_preview() == {'FINISHED'}
assert len(legacy[snow.PREVIEW]["hidden"]) == 3
assert max(v.co.z for v in legacy.data.vertices) < 0.2
assert_manifold(legacy.data)
contact_mesh = legacy.data
modifier = legacy.modifiers[snow.SMOOTH]
assert addon.surface.is_surface(modifier)
prev_height = max(v.co.z for v in legacy.evaluated_get(context.evaluated_depsgraph_get()).data.vertices)
assert bpy.ops.snow_shaker.adjust_preview(
    depth=0.25, min_patch=snow.DEFAULT_MIN_PATCH, coverage=1, seed=1, smoothing=1) == {'FINISHED'}
context.view_layer.update()
assert legacy.data == contact_mesh
assert max(v.co.z for v in legacy.evaluated_get(context.evaluated_depsgraph_get()).data.vertices) > prev_height
print("Geometry Nodes changed preview depth without rebuilding the contact mesh")
assert bpy.ops.snow_shaker.adjust_preview(depth=0.25, min_patch=3, coverage=0, seed=2, smoothing=2) == {'FINISHED'}
assert not legacy.data.polygons and len(legacy[snow.PREVIEW]["hits"]) == 8 * 7
assert bpy.ops.snow_shaker.adjust_preview(depth=0.25, min_patch=1, coverage=1, seed=2, smoothing=2) == {'FINISHED'}
assert not list(legacy[snow.PREVIEW]["hidden"])
assert max(v.co.z for v in legacy.data.vertices) > 1.1
assert addon.surface.modifier_input(modifier, "Smoothing").value == 2
assert_manifold(legacy.data)
assert bpy.ops.snow_shaker.clean_preview() == {'FINISHED'}
assert max(v.co.z for v in legacy.data.vertices) < 0.3
assert bpy.ops.snow_shaker.clean_preview() == {'CANCELLED'}
print("Closed narrow patches retained, loose and upper layers cleaned, and preview edits reversible")

assert addon.surface.modifier_input(modifier, addon.surface.REMOVE_BOTTOM).value is False
addon.surface.modifier_input(modifier, "Smoothing").value = 0
addon.surface.modifier_input(modifier, addon.surface.REMOVE_BOTTOM).value = True
legacy.update_tag()
context.view_layer.update()
evaluated = legacy.evaluated_get(context.evaluated_depsgraph_get()).data
assert len(evaluated.polygons) == len(legacy.data.polygons) - 5, "Only the five underside quads should be removed"
assert bpy.ops.snow_shaker.bake_snow() == {'FINISHED'}
assert not legacy.modifiers and legacy.data.uv_layers.active
assert len(legacy.data.polygons) == 17
assert len({tuple(item.vector) for item in legacy.data.uv_layers.active.uv}) > 20
print("Optional bottom removal kept the top and walls and baked an open mesh with packed UVs")

legacy.select_set(False)
brushed.select_set(True)
context.view_layer.objects.active = brushed
assert bpy.ops.snow_shaker.adjust_preview(depth=0.12, min_patch=3, coverage=0, seed=2, smoothing=1) == {'FINISHED'}
assert not brushed.data.polygons and not bpy.ops.snow_shaker.bake_snow.poll()
assert bpy.ops.snow_shaker.adjust_preview(depth=0.12, min_patch=3, coverage=1, seed=2, smoothing=1) == {'FINISHED'}
assert snow.load_hits(brushed[snow.PREVIEW])[0, 0][0].amount == 0
assert min(v.co.xy.length for v in brushed.data.vertices) > 0.16

preview.select_set(True)
simulated.select_set(True)
floor.select_set(True)
ground_uvs = [tuple(item.vector) for item in floor.data.uv_layers.active.uv]
previews = (brushed, preview, simulated)
smoothing_counts = [len(obj.data.polygons) for obj in previews]
assert bpy.ops.snow_shaker.bake_snow() == {'FINISHED'}
assert context.active_object == brushed and floor.select_get()
assert [tuple(item.vector) for item in floor.data.uv_layers.active.uv] == ground_uvs
for obj, original_count in zip(previews, smoothing_counts, strict=True):
    assert snow.PREVIEW not in obj and obj.get(snow.SNOW_TAG) and not obj.modifiers
    assert len(obj.data.polygons) == 4 * original_count
    assert obj.data.materials[0].name == "Snow Shaker Snow"
    layer = obj.data.uv_layers.active
    assert layer is not None
    uv = [item.vector.copy() for item in layer.uv]
    assert all(-1e-4 <= x <= 1.0001 and -1e-4 <= y <= 1.0001 for x, y in uv)
    assert len({tuple(point) for point in uv}) > 50
    area = Counter()
    for face in obj.data.polygons:
        points = [uv[i] for i in face.loop_indices]
        twice_area = sum(a.x * b.y - a.y * b.x for a, b in zip(points, points[1:] + points[:1]))
        area["mapped" if abs(twice_area) > 1e-10 else "collapsed"] += 1
    assert area["mapped"] >= len(obj.data.polygons) * 0.995, area
    assert_manifold(obj.data)
print("Baked subdivision, manifold geometry, packed UVs, and selection restoration passed")


gap_cell = 0.20
gap_hits = {(i, j): [snow.Hit(0, 0, 0, 1)] for i in range(-5, 5) for j in range(-3, 4)
            if i != -1}
gap_hits[-1, 0] = [snow.Hit(0, 0, 0, 1, 0.0)]
gap_hits[10, 0] = [snow.Hit(0, 0, 0, 1)]
gap_hits[11, 1] = [snow.Hit(0, 0, 0, 1)]
old_preview = addon.preview_from_hits(context, gap_hits, gap_cell, settings.depth, 1)
assert (-1, 1) not in snow.load_hits(old_preview[snow.PREVIEW])
assert bpy.ops.snow_shaker.adjust_preview(
    depth=settings.depth, seed=1, min_patch=3, coverage=1, smoothing=1, fill_gaps=True) == {'FINISHED'}
updated = snow.load_hits(old_preview[snow.PREVIEW])
assert all(updated[-1, j][0].amount > 0 for j in (-3, -2, -1, 1, 2, 3))
assert updated[-1, 0][0].amount == 0
assert (10, 1) not in updated and (11, 0) not in updated, "Two loose deposits should stay separate"
assert_manifold(old_preview.data)

platforms = BVHTree.FromPolygons(
    [(-2, -1, 0), (-0.2, -1, 0), (-0.2, 1, 0), (-2, 1, 0),
     (0.0, -1, 0), (2, -1, 0), (2, 1, 0), (0.0, 1, 0)], [(0, 1, 2, 3), (4, 5, 6, 7)])
unbridged = {(i, j): [snow.Hit(0, 0, 0, 1)] for i in range(-5, 5) for j in range(-3, 4) if i != -1}
assert snow.fill_supported_gaps(unbridged, platforms, gap_cell, radians(74)) == 0

seam = {(i, j): [snow.Hit(0, 0, 0, 1)] for i in range(-5, 5) for j in range(-3, 4)
        if i not in {-1, 0}}
seam[-1, 0] = [snow.Hit(0, 0, 0, 1, 0.0)]
snow.fill_supported_gaps(seam, brush_tree, gap_cell, radians(74))
assert all(seam[i, j][0].amount > 0 for i in (-1, 0) for j in (-3, -2, -1, 1, 2, 3))
assert seam[-1, 0][0].amount == 0, "A wider fill reopened a shoveled section"
seam_preview = addon.preview_from_hits(context, seam, gap_cell, settings.depth, 1)
assert_manifold(seam_preview.data)

rim = snow.round_rim([(0, 0, 0), (1, 1, 0), (2, 1, 1), (3, 0, 1)],
                     [(0, 1), (1, 2), (2, 3), (3, 0)], 1.0)
assert 0.17 < rim[0].x < 0.30 and 0.17 < rim[0].y < 0.30

shoveled_hits = {(i, j): [snow.Hit(0, 0, 0, 1, float(not (2 <= i <= 4 and 2 <= j <= 4)))]
                 for i in range(7) for j in range(7)}
vertices, faces, _ = snow.snow_mesh(shoveled_hits, gap_cell, settings.depth, 1)
shell = BVHTree.FromPolygons(vertices, faces)
assert shell.ray_cast((0.7, 0.7, 0.4), snow.DOWN)[0] is None
assert shell.ray_cast((0.25, 0.7, 0.4), snow.DOWN)[0] is not None
print("Supported gaps filled, isolated samples suppressed, and rounded shovel opening preserved")


def stepped_snow(height):
    return {(i, j): [snow.Hit(0 if i < 0 else height, 0, 0, 1)]
            for i in range(-4, 4) for j in range(-3, 3)}


contact = addon.preview_from_hits(context, stepped_snow(0.15), 0.12, 0.26, 1)
assert_manifold(contact.data)
assert connected_parts(contact.data) == 1, "Overlapping snow across a step should share topology"
assert bpy.ops.snow_shaker.bake_snow() == {'FINISHED'}
assert connected_parts(contact.data) == 1 and contact.data.uv_layers.active
assert_manifold(contact.data)

gap = addon.preview_from_hits(context, stepped_snow(0.45), 0.12, 0.26, 1)
assert connected_parts(gap.data) == 2, "A real height gap should leave separate shells"
assert_manifold(gap.data)

adjustable_contact = addon.preview_from_hits(context, stepped_snow(0.15), 0.12, 0.07, 1)
raw_contact = adjustable_contact.data
assert connected_parts(raw_contact) == 2
assert bpy.ops.snow_shaker.adjust_preview(
    depth=0.26, min_patch=snow.DEFAULT_MIN_PATCH, coverage=1, seed=1, smoothing=1) == {'FINISHED'}
context.view_layer.update()
evaluated_contact = adjustable_contact.evaluated_get(context.evaluated_depsgraph_get()).data
assert adjustable_contact.data == raw_contact
assert connected_parts(evaluated_contact) == 1, "The modifier should fuse contact created by changing depth"
assert_manifold(evaluated_contact)
assert bpy.ops.snow_shaker.bake_snow() == {'FINISHED'}
assert connected_parts(adjustable_contact.data) == 1 and adjustable_contact.data.uv_layers.active
assert_manifold(adjustable_contact.data)

open_preview = addon.preview_from_hits(context, stepped_snow(0.15), 0.12, 0.07, 1)
bm = bmesh.new()
bm.from_mesh(open_preview.data)
bmesh.ops.delete(bm, geom=[next(iter(bm.faces))], context='FACES_ONLY')
bm.to_mesh(open_preview.data)
bm.free()
addon.set_smoothing(open_preview, 0)
addon.set_surface_depth(open_preview, 0.26)
context.view_layer.update()
evaluated_open = open_preview.evaluated_get(context.evaluated_depsgraph_get()).data
assert len(evaluated_open.polygons) == len(open_preview.data.polygons)
assert connected_parts(evaluated_open) == 2, "Open user-edited shells should stay editable"

stack = {(i, j): [snow.Hit(z, 0, 0, 1) for z in (0.0, 0.14, 0.65)]
         for i in range(-3, 3) for j in range(-3, 3)}
stacked = addon.preview_from_hits(context, stack, 0.12, 0.26, 1)
assert connected_parts(stacked.data) == 2, "Only the overlapping layers should become one shell"
assert all(hit.visible for layers in snow.load_hits(stacked[snow.PREVIEW]).values() for hit in layers)
assert_manifold(stacked.data)
print("Touching snow contacts fused into manifold editable shells across steps and stacked layers")
