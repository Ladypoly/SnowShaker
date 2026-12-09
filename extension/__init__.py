# SPDX-License-Identifier: GPL-3.0-or-later

from collections import deque
from contextlib import contextmanager
from importlib import reload
from itertools import islice
from math import pi, radians
from random import Random
from sys import modules
from time import perf_counter

import bpy
import numpy as np
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, FloatProperty, IntProperty, PointerProperty
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

# Blender can reload the add-on entry point while retaining its imported modules.
for _name in ("snow", "fall", "billboards", "interaction", "live", "surface"):
    _module = modules.get(f"{__package__}.{_name}")
    if _module is not None:
        reload(_module)

from . import billboards, interaction, live, snow, surface
from .fall import Snowfall

SNOW_SLOPE = radians(74)
CANOPY_REACH = radians(52)


@contextmanager
def wait_cursor(window):
    window.cursor_modal_set('WAIT')
    try:
        yield
    finally:
        window.cursor_modal_restore()


class SnowShakerSettings(bpy.types.PropertyGroup):
    brush_radius: IntProperty(
        name="Brush Radius", description="Brush radius in viewport pixels (F)",
        default=62, min=6, max=480, soft_max=240, subtype='PIXEL',
    )


def snow_material():
    material = bpy.data.materials.get("Snow Shaker Snow")
    if material is not None:
        return material
    material = bpy.data.materials.new("Snow Shaker Snow")
    material.diffuse_color = (0.90, 0.95, 1.0, 1)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    surface = nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = material.diffuse_color
    surface.inputs["Roughness"].default_value = 0.8
    surface.inputs["Subsurface Weight"].default_value = 0.07
    coordinates = nodes.new('ShaderNodeTexCoord')
    grain = nodes.new('ShaderNodeTexNoise')
    grain.inputs["Scale"].default_value = 48
    bump = nodes.new('ShaderNodeBump')
    bump.inputs["Strength"].default_value = 0.22
    bump.inputs["Distance"].default_value = 0.012
    coordinates.location, grain.location, bump.location = (-700, -60), (-490, -60), (-230, -60)
    links.new(coordinates.outputs["Object"], grain.inputs["Vector"])
    links.new(grain.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], surface.inputs["Normal"])
    return material


def new_mesh(hits, cell, depth, seed, min_patch, coverage=1.0):
    vertices, faces, support = snow.snow_mesh(hits, cell, depth, seed, min_patch, coverage)
    if not faces:
        return None
    mesh = bpy.data.meshes.new("Snow Shaker")
    try:
        mesh.from_pydata(vertices, [], faces, shade_flat=False)
        height = mesh.attributes.new(surface.SUPPORT, 'FLOAT', 'POINT')
        height.data.foreach_set("value", support)
        factor = mesh.attributes.new(surface.THICKNESS, 'FLOAT', 'POINT')
        factor.data.foreach_set("value", [(v[2] - base) / depth for v, base in zip(vertices, support, strict=True)])
        mesh.update()
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise
    return mesh


def create_preview(context, tree, bounds, columns, cell, depth):
    hits = snow.sample_snow(tree, bounds, columns, cell, 1.0, SNOW_SLOPE, CANOPY_REACH, 1)
    if not hits:
        raise snow.ShakerError("No snow landed on the surfaces in this area")
    snow.fill_supported_gaps(hits, tree, cell, SNOW_SLOPE)
    return preview_from_hits(context, hits, cell, depth, 1)


def preview_from_hits(context, hits, cell, depth, seed, min_patch=snow.DEFAULT_MIN_PATCH):
    mesh = new_mesh(hits, cell, depth, seed, min_patch)
    if mesh is None:
        raise snow.ShakerError("Snow was too sparse to form a patch. Lower Min Patch Size or concentrate the snowfall")
    obj = preview_object(context, mesh, depth)
    obj[snow.PREVIEW] = snow.store_hits(hits, cell, depth, seed, min_patch)
    select_preview(context, obj)
    return obj


def preview_object(context, mesh, depth):
    obj = bpy.data.objects.new("Snow Preview", mesh)
    try:
        obj[snow.SNOW_TAG] = True
        mesh.materials.append(snow_material())
        modifier = obj.modifiers.new(snow.SMOOTH, 'NODES')
        modifier.node_group = surface.node_group()
        set_surface_depth(obj, depth)
        set_smoothing(obj, 1)
        collection = context.collection
        if collection.library is not None:
            collection = context.scene.collection
        collection.objects.link(obj)
    except Exception:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        raise
    if context.space_data and context.space_data.type == 'VIEW_3D' and context.space_data.local_view:
        obj.local_view_set(context.space_data, True)
    return obj


def select_preview(context, obj):
    for selected in context.selected_objects:
        selected.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def is_preview(obj):
    return obj is not None and obj.type == 'MESH' and obj.library is None and snow.PREVIEW in obj


def set_smoothing(obj, levels):
    modifier = obj.modifiers.get(snow.SMOOTH)
    if surface.is_surface(modifier):
        surface.modifier_input(modifier, "Smoothing").value = levels
        obj.update_tag()
        return
    if modifier is None:
        if levels == 0:
            return
        modifier = obj.modifiers.new(snow.SMOOTH, 'SUBSURF')
        modifier.uv_smooth = 'PRESERVE_BOUNDARIES'
    modifier.levels = modifier.render_levels = levels


def set_surface_depth(obj, depth):
    modifier = obj.modifiers.get(snow.SMOOTH)
    if surface.is_surface(modifier):
        surface.modifier_input(modifier, "Snow Depth").value = depth
        obj.update_tag()


def replace_preview_mesh(obj, mesh, state=None):
    previous = obj.data
    if mesh is None:
        mesh = bpy.data.meshes.new("Snow Shaker")
    try:
        for material in previous.materials:
            mesh.materials.append(material)
        if state is not None:
            obj[snow.PREVIEW] = state
        obj.data = mesh
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise
    if previous.users == 0:
        bpy.data.meshes.remove(previous)


def remove_preview(obj):
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)


def rebuild_preview(obj, depth, seed, min_patch, coverage, gap_tree=None):
    state = obj[snow.PREVIEW]
    cell = state["cell"]
    hits = snow.load_hits(state)
    visible_before = sum(hit.amount > 0 and hit.visible for layers in hits.values() for hit in layers)
    if gap_tree is not None:
        snow.fill_supported_gaps(hits, gap_tree, cell, SNOW_SLOPE, obj.matrix_world)
    mesh = new_mesh(hits, cell, depth, seed, min_patch, coverage)
    replace_preview_mesh(obj, mesh, snow.store_hits(hits, cell, depth, seed, min_patch, coverage))
    set_surface_depth(obj, depth)
    visible_after = sum(hit.visible for layers in hits.values() for hit in layers)
    return visible_before - visible_after


class SNOWSHAKER_OT_shake_scene(bpy.types.Operator):
    bl_idname = "snow_shaker.shake_scene"
    bl_label = "Cover Selected"
    bl_description = "Sprinkle snow onto selected visible objects and their evaluated instances"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and any(
            not obj.get(snow.SNOW_TAG) and (obj.type in snow.MESH_TYPES or obj.instance_type != 'NONE')
            for obj in context.selected_objects)

    def execute(self, context):
        try:
            with wait_cursor(context.window):
                tree, bounds = snow.scene_geometry(context, True)
                cell = snow.scene_cell_size(bounds)
                for _ in range(5):
                    try:
                        columns = snow.scene_columns(bounds, cell)
                        break
                    except snow.ShakerError:
                        cell *= 1.6
                else:
                    raise snow.ShakerError("Selection is too wide. Select fewer objects or use Brush Snow")
                create_preview(context, tree, bounds, columns, cell, cell * 0.9)
        except snow.ShakerError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "Created a Snow Preview")
        return {'FINISHED'}


class SnowBrush:
    persistent_session = False

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        self._area = context.area
        self._region = context.region if context.region and context.region.type == 'WINDOW' else next(
            region for region in context.area.regions if region.type == 'WINDOW')
        self._view = context.region_data or context.space_data.region_3d
        self._workspace = context.workspace
        self._mode = interaction.active_mode(context)
        self._stamps = []
        self._last = None
        self._painting = False
        start = self.initial_pointer(event)
        if start is not None and not self.begin(context, *start):
            return {'CANCELLED'}
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def initial_pointer(self, event):
        start = self._mode.stroke_start if self._mode is not None else None
        if start is None and event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            return event.mouse_x, event.mouse_y
        return start

    def begin(self, context, mouse_x, mouse_y):
        try:
            with wait_cursor(context.window):
                self.prepare(context)
            coords = self.mouse_position(mouse_x, mouse_y)
            self._cursor = self.anchor(coords)
            if self._cursor is None:
                raise snow.ShakerError("Start the stroke over " + self.target)
            self._radius = self.radius_at(context, coords)
            self.start_stroke(context)
        except snow.ShakerError as error:
            self.report({'WARNING'}, str(error))
            return False
        self._painting = True
        self.paint()
        self._workspace.status_text_set("Release to apply   •   Enter Apply and turn off   •   Esc / RMB Cancel and turn off")
        self._area.tag_redraw()
        return True

    def anchor(self, coords):
        return self.pick(coords)

    def radius_at(self, context, coords):
        size = context.scene.snow_shaker.brush_radius
        world_cursor = self._matrix @ self._cursor
        pixel = view3d_utils.location_3d_to_region_2d(self._region, self._view, world_cursor)
        if pixel is not None:
            coords = pixel
        edge = view3d_utils.region_2d_to_location_3d(
            self._region, self._view, (coords[0] + size, coords[1]), world_cursor)
        return max(0.0001, (self._inverse @ edge - self._cursor).length)

    def start_stroke(self, context):
        pass

    def mouse_position(self, x, y):
        return x - self._region.x, y - self._region.y

    def pick(self, coords):
        if not (0 <= coords[0] < self._region.width and 0 <= coords[1] < self._region.height):
            return None
        origin = view3d_utils.region_2d_to_origin_3d(self._region, self._view, coords)
        direction = view3d_utils.region_2d_to_vector_3d(self._region, self._view, coords)
        return self._tree.ray_cast(self._inverse @ origin, self._inverse.to_3x3() @ direction)[0]

    def paint(self):
        location = self._cursor
        if location is None:
            self._last = None
            return
        if len(self._stamps) >= 2400:
            return
        if self._last is None:
            self._stamps.append(location)
        else:
            step = max(self._cell * 0.6, self._radius * 0.34)
            distance = (location - self._last).length
            if distance < step:
                return
            if distance <= self._radius * 2.5:
                segments = int(distance / step) + 1
                self._stamps.extend(self._last.lerp(location, s / segments) for s in range(1, segments + 1))
            else:
                self._stamps.append(location)
        self._last = location

    def cancel(self, context):
        mode = interaction.active_mode(context)
        if mode is None:
            self._workspace.status_text_set(None)
        else:
            mode.show_status()
        self._area.tag_redraw()

    def release(self, context):
        return self.apply_stroke(context)

    def start_drag(self, context, event):
        return {'RUNNING_MODAL'} if self.begin(context, event.mouse_x, event.mouse_y) else {'CANCELLED'}

    def end_drag(self, context):
        return self.release(context)

    def apply_stroke(self, context):
        try:
            with wait_cursor(context.window):
                self.finish(context)
        except snow.ShakerError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        finally:
            self.cancel(context)
        return {'FINISHED'}

    def modal(self, context, event):
        if context.area != self._area or context.mode != 'OBJECT':
            self.cancel(context)
            return {'CANCELLED'}
        mode = interaction.active_mode(context)
        if event.value == 'PRESS' and event.type in interaction.EXIT_KEYS:
            if mode is not None:
                mode.stop()
            if event.type in interaction.CONFIRM_KEYS and (self._painting or self.persistent_session):
                self._painting = False
                return self.release(context)
            self.cancel(context)
            return {'CANCELLED'}
        if self._mode is not None and self._mode is not mode:
            self.cancel(context)
            return {'CANCELLED'}
        if not self._painting and event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            return self.start_drag(context, event)
        released = event.type == 'LEFTMOUSE' and event.value == 'RELEASE'
        if self._painting and (released or event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}):
            if mode is not None:
                mode.track_pointer(event)
            self._cursor = self.pick(self.mouse_position(event.mouse_x, event.mouse_y))
            self.paint()
            self._area.tag_redraw()
            if released:
                self._painting = False
                return self.end_drag(context)
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}


class SnowfallBrush(SnowBrush):
    target = "a scene surface"

    def prepare(self, context):
        self._tree, _ = snow.scene_geometry(context, False)
        self._matrix = self._inverse = Matrix.Identity(4)

    def setup_landing(self, context):
        self._cell = max(self._radius / 7.0, 0.0001)
        self._depth = self._cell * 0.9
        self._merge_target = None
        self._landing_frame = Matrix.Identity(4)
        grid_radius = self._radius
        target = context.active_object
        self._separate = bool(is_preview(target))
        if self._separate:
            frame = target.matrix_world.copy()
            x, y, z = frame.to_3x3().col
            # The stored lattice can follow translation, yaw, and scale with Z still up.
            if (min(x.length, y.length, z.length) > 1e-8
                    and abs(x.z) < x.length * 1e-4 and abs(y.z) < y.length * 1e-4
                    and z.z > z.length * 0.9999
                    and abs(frame.to_3x3().determinant()) > x.length * y.length * z.length * 1e-6):
                self._merge_target = target
                self._landing_frame = frame
                self._cell = target[snow.PREVIEW]["cell"]
                self._depth = target[snow.PREVIEW]["depth"]
                grid_radius /= max(x.length, y.length)
                self._separate = False
        return grid_radius

    def commit_deposits(self, context, additions, *, amount_limit=3.2):
        if not additions:
            raise snow.ShakerError("No snow landed. Aim at an upward-facing surface")
        obj = self._merge_target
        if obj is None:
            snow.fill_supported_gaps(additions, self._tree, self._cell, SNOW_SLOPE, self._landing_frame)
            preview_from_hits(context, additions, self._cell, self._depth, 1)
            if self._separate:
                self.report({'INFO'}, "Started a new preview because the selected snow grid is tilted or scaled flat")
            return
        if not is_preview(obj) or obj.matrix_world != self._landing_frame:
            raise snow.ShakerError("The selected snow preview changed during the stroke. Try again")
        state = obj[snow.PREVIEW]
        cell, depth, seed = state["cell"], state["depth"], state["seed"]
        min_patch, coverage = state.get("min_patch", snow.DEFAULT_MIN_PATCH), state.get("coverage", 1.0)
        hits = snow.load_hits(state)
        added = snow.merge_hits(hits, additions, cell, amount_limit=amount_limit)
        filled = snow.fill_supported_gaps(hits, self._tree, cell, SNOW_SLOPE, self._landing_frame, around=additions)
        if not added and not filled:
            self.report({'INFO'}, "Snow has reached its depth limit here")
            return
        mesh = new_mesh(hits, cell, depth, seed, min_patch, coverage)
        replace_preview_mesh(obj, mesh, snow.store_hits(hits, cell, depth, seed, min_patch, coverage))
        select_preview(context, obj)
        if mesh is None:
            self.report({'INFO'}, "Snow was added to the preview. Use Adjust Snow to reveal more deposits")


class SNOWSHAKER_OT_brush_snow(SnowfallBrush, bpy.types.Operator):
    bl_idname = "snow_shaker.brush_snow"
    bl_label = "Brush Snow"
    bl_description = "Drop particles with large flakes. Release to build or extend an editable Snow Preview"
    bl_options = {'UNDO'}

    def invoke(self, context, event):
        self._handler = self._timer = None
        return super().invoke(context, event)

    def start_stroke(self, context):
        grid_radius = self.setup_landing(context)
        height = min(4.0, self._radius * 1.65)
        self._simulation = Snowfall(self._tree, self._cell, self._radius, height, 1.0, SNOW_SLOPE, 1,
                                    landing_frame=self._landing_frame if self._merge_target else None)
        area = pi * (grid_radius / self._cell) ** 2
        self._burst = min(320, max(14, int(area * 1.8)))
        self._rate = min(900, max(110, area * 3.2))
        self._carry = 0.0
        self._settled_sprites = None
        self._drawn_revision = -1
        self._settled_sprite_size = self._cell * max(col.length for col in self._landing_frame.col[:2]) * 0.46
        self._last_tick = perf_counter()
        self._manager = context.window_manager
        self._handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_flakes, (), 'WINDOW', 'POST_VIEW')
        self._timer = self._manager.event_timer_add(1 / 30, window=context.window)

    def paint(self):
        first = len(self._stamps)
        super().paint()
        for index in range(first, len(self._stamps)):
            count = self._burst if index == 0 else max(3, self._burst // 3)
            self._simulation.emit(self._stamps[index], count)

    def modal(self, context, event):
        if (context.area != self._area or context.mode != 'OBJECT'
                or self._timer is None or event.type != 'TIMER'):
            return super().modal(context, event)
        now = perf_counter()
        dt = min(0.1, now - self._last_tick)
        if dt < 1 / 120:
            return {'PASS_THROUGH'}
        self._last_tick = now
        if self._painting and self._cursor is not None:
            self._carry += self._rate * dt
            count = int(self._carry)
            self._simulation.emit(self._cursor, count)
            self._carry -= count
        self._simulation.step(dt)
        self._area.tag_redraw()
        return {'PASS_THROUGH'}

    def draw_flakes(self):
        if bpy.context.area != self._area:
            return
        if self._drawn_revision != self._simulation.revision:
            positions = [
                (*(self._landing_frame @ Vector(((i + 0.5) * self._cell, (j + 0.5) * self._cell,
                                                 hit.z + min(self._cell * 0.22, self._depth * 0.3)))),
                 min(1.0, hit.amount * 0.5))
                for (i, j), layers in islice(reversed(self._simulation.hits.items()), 1600)
                for hit in layers[:2]
            ]
            self._settled_sprites = billboards.upload(positions)
            self._drawn_revision = self._simulation.revision
        flakes = billboards.upload([(*flake.position, flake.phase / (2 * pi)) for flake in self._simulation.flakes])
        billboards.draw(self._view, (self._settled_sprites, billboards.SETTLED, self._settled_sprite_size),
                        (flakes, billboards.FALLING, self._radius * 0.082))

    def cancel(self, context):
        if self._timer is not None:
            self._manager.event_timer_remove(self._timer)
            self._timer = None
        if self._handler is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._handler, 'WINDOW')
            self._handler = None
        self._settled_sprites = None
        super().cancel(context)

    def finish(self, context):
        self._simulation.settle()
        self.commit_deposits(context, self._simulation.hits)


class ShovelBrush(SnowBrush):
    target = "the snow preview"

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return super().poll(context) and is_preview(obj) and bool(obj.data.polygons)

    def prepare(self, context):
        self._object = context.active_object
        self._cell = self._object[snow.PREVIEW]["cell"]
        self._matrix = self._object.matrix_world.copy()
        self._inverse = self._matrix.inverted_safe()
        evaluated = self._object.evaluated_get(context.evaluated_depsgraph_get())
        mesh = evaluated.data
        self._tree = BVHTree.FromPolygons([v.co for v in mesh.vertices],
                                          [tuple(p.vertices) for p in mesh.polygons])

    def start_stroke(self, context):
        self._radius = max(self._radius, self._cell * 0.72)


class SNOWSHAKER_OT_shovel_snow(ShovelBrush, bpy.types.Operator):
    bl_idname = "snow_shaker.shovel_snow"
    bl_label = "Shovel Snow"
    bl_description = "Drag through snow and release to clear a path and pile snow along its edges"
    bl_options = {'UNDO'}

    def invoke(self, context, event):
        self._puff_handler = self._puff_timer = None
        return super().invoke(context, event)

    def start_stroke(self, context):
        super().start_stroke(context)
        self._puffs = deque(maxlen=150)
        self._puff_random = Random(1)
        self._puff_manager = context.window_manager
        self._puff_handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_puffs, (), 'WINDOW', 'POST_VIEW')
        self._puff_timer = self._puff_manager.event_timer_add(1 / 30, window=context.window)

    def paint(self):
        first = len(self._stamps)
        super().paint()
        now = perf_counter()
        rng = self._puff_random
        for index in range(first, len(self._stamps)):
            point = self._stamps[index]
            tangent = point - self._stamps[index - 1] if index else Vector((1, 0, 0))
            tangent.z = 0
            tangent.normalize()
            side = Vector((-tangent.y, tangent.x, 0))
            for grain in range(10):
                sign = 1 if grain % 2 else -1
                start = point + side * (sign * rng.uniform(0.13, 0.62) * self._radius)
                direction = tangent * rng.uniform(0.04, 0.30) + side * (sign * rng.uniform(0.2, 0.81))
                direction.z = rng.uniform(0.39, 0.94)
                self._puffs.append((now, start, direction * self._radius, rng.uniform(0.31, 0.50)))

    def modal(self, context, event):
        if event.type == 'TIMER' and self._puff_timer is not None and self._puffs:
            self._area.tag_redraw()
        return super().modal(context, event)

    def draw_puffs(self):
        if bpy.context.area != self._area:
            return
        now = perf_counter()
        while self._puffs and now - self._puffs[0][0] >= 0.50:
            self._puffs.popleft()
        samples = []
        for born, start, travel, duration in self._puffs:
            age = (now - born) / duration
            if age < 1:
                lift = 0.07 * self._radius + travel.z * age * (1.0 - age)
                position = start + travel * age
                position.z = start.z + lift
                samples.append((*(self._matrix @ position), 1.0 - age))
        puffs = billboards.upload(samples)
        billboards.draw(self._view, (puffs, billboards.PUFFS, self._radius * 0.095))

    def cancel(self, context):
        if self._puff_timer is not None:
            self._puff_manager.event_timer_remove(self._puff_timer)
            self._puff_timer = None
        if self._puff_handler is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._puff_handler, 'WINDOW')
            self._puff_handler = None
        super().cancel(context)

    def finish(self, context):
        obj = self._object
        if not is_preview(obj):
            raise snow.ShakerError("Select a Snow Preview before shoveling")
        state = obj[snow.PREVIEW]
        cell, depth, seed = state["cell"], state["depth"], state["seed"]
        min_patch = state.get("min_patch", snow.DEFAULT_MIN_PATCH)
        coverage = state.get("coverage", 1.0)
        hits = snow.load_hits(state)
        if not snow.shovel_snow(hits, self._stamps, self._radius, cell, depth, seed):
            raise snow.ShakerError("The shovel stroke missed the snow")
        mesh = new_mesh(hits, cell, depth, seed, min_patch, coverage)
        if mesh is None and not any(hit.amount > 0 for layers in hits.values() for hit in layers):
            remove_preview(obj)
        else:
            replace_preview_mesh(obj, mesh, snow.store_hits(hits, cell, depth, seed, min_patch, coverage))
        self.report({'INFO'}, "Shoveled the Snow Preview")


LIVE_STROKES = set()


@persistent
def stop_live_strokes(_=None):
    for stroke in tuple(LIVE_STROKES):
        stroke.cancel(bpy.context)


class LiveBrush(SnowBrush):
    @classmethod
    def poll(cls, context):
        if not live.available():
            cls.poll_message_set("Live simulation requires the Windows x64 build and a Vulkan 1.2 GPU")
            return False
        return super().poll(context)

    def invoke(self, context, event):
        self._worker = self._handler = self._timer = None
        self._area_handler = None
        self._grain_sprites = None
        self._ending = self._closed = self._moved = False
        return super().invoke(context, event)

    def start_worker(self, context, frame):
        self._worker = live.Worker(self._patch)
        self._area_frame = frame.copy()
        self._world_matrix = np.asarray(frame, dtype=np.float32)
        scale = max(col.length for col in frame.col[:2])
        self._sprite_size = self._cell * scale * 0.40
        self._positions = []
        self._manager = context.window_manager
        self._handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_grains, (), 'WINDOW', 'POST_VIEW')
        self._area_handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_area, (), 'WINDOW', 'POST_PIXEL')
        self._timer = self._manager.event_timer_add(1 / 45, window=context.window)
        LIVE_STROKES.add(self)

    def draw_area(self):
        context = bpy.context
        if context.area == self._area and context.region == self._region:
            patch = self._patch
            width = patch.domain / patch.scale
            frame = self._area_frame
            corners = [frame @ Vector((patch.x0 + x * width, patch.y0 + y * width, patch.center.z))
                       for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
            interaction.draw_simulation_area(self._region, context.region_data, frame @ patch.center, corners)

    def release(self, context):
        if not self._moved:
            self.cancel(context)
            return {'CANCELLED'}
        self._ending = True
        self._workspace.status_text_set("Settling snow   •   Esc / RMB Cancel")
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if self._closed:
            return {'CANCELLED', 'PASS_THROUGH'}
        mode = interaction.active_mode(context)
        if (context.area != self._area or context.mode != 'OBJECT'
                or (mode is not None and mode.mode != self.brush_mode)):
            self.cancel(context)
            return {'CANCELLED', 'PASS_THROUGH'}
        if event.type == 'TIMER' and self._timer is not None:
            if self._mode is not None and self._mode is not mode and not self._ending:
                self.cancel(context)
                return {'CANCELLED'}
            try:
                frame = self._worker.poll()
                if frame is not None:
                    final, self._positions = frame
                    if final:
                        return self.apply_stroke(context)
                    if self._moved and self._positions:
                        self.preview_grains()
                if self._moved and not self._worker.pending:
                    self.step_worker()
            except (OSError, RuntimeError, snow.ShakerError) as error:
                self.report({'WARNING'}, str(error))
                self.cancel(context)
                return {'CANCELLED'}
            return {'RUNNING_MODAL'}
        if self._ending and event.type not in interaction.CANCEL_KEYS:
            return {'PASS_THROUGH'} if event.type == 'TIMER' else {'RUNNING_MODAL'}
        return super().modal(context, event)

    def world_grains(self, positions):
        patch = self._patch
        grains = positions[:, (0, 2, 1, 3)]
        local = grains[:, :3] / patch.scale + np.asarray((patch.x0, patch.y0, patch.z0), dtype=np.float32)
        grains[:, :3] = local @ self._world_matrix[:3, :3].T + self._world_matrix[:3, 3]
        return grains

    def cancel(self, context):
        if self._closed:
            return
        self._closed = True
        LIVE_STROKES.discard(self)
        if self._timer is not None:
            self._manager.event_timer_remove(self._timer)
        if self._handler is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._handler, 'WINDOW')
        if self._area_handler is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._area_handler, 'WINDOW')
        self._grain_sprites = None
        if self._worker is not None:
            self._worker.close()
        super().cancel(context)


class SNOWSHAKER_OT_live_shovel(LiveBrush, ShovelBrush, bpy.types.Operator):
    bl_idname = "snow_shaker.live_shovel"
    bl_label = "Live Shovel"
    bl_description = "Simulate and push a local patch of snow. Press Enter or click Live Shovel again to apply"
    bl_options = {'UNDO'}
    brush_mode = 'LIVE_SHOVEL'
    persistent_session = True

    def invoke(self, context, event):
        self._original = self._draft = None
        self._park = None
        self._pushed = False
        result = super().invoke(context, event)
        self._painting = False
        if result == {'RUNNING_MODAL'} and self._mode is not None:
            self._mode.session = self
            self._mode.show_status()
        return result

    def initial_pointer(self, event):
        x, y = interaction.viewport_center(self._area, self._region)
        return self._region.x + x, self._region.y + y

    def anchor(self, coords):
        cursor = self.pick(coords)
        if cursor is not None:
            return cursor
        center = sum((Vector(corner) for corner in self._object.bound_box), Vector()) / 8
        point = view3d_utils.region_2d_to_location_3d(self._region, self._view, coords, self._matrix @ center)
        return self._tree.find_nearest(self._inverse @ point)[0]

    def start_stroke(self, context):
        obj = self._object
        record = obj[snow.PREVIEW]
        self._stored_depth = record["depth"]
        modifier = obj.modifiers.get(snow.SMOOTH)
        self._effective_depth = (surface.modifier_input(modifier, "Snow Depth").value
                                 if surface.is_surface(modifier) else self._stored_depth)
        with wait_cursor(context.window):
            self._patch = live.Patch(context, obj, self._cursor, self._radius, self._effective_depth)
            self.start_worker(context, self._matrix)
        self._goal = self._patch.start
        self._blade_width = self._patch.blade_size[0]
        self._moved = True

    def start_drag(self, context, event):
        if (event.shift or event.ctrl or event.alt or event.oskey
                or (self._mode is not None and self._mode.canvas_region(event.mouse_x, event.mouse_y) is None)):
            return {'PASS_THROUGH'}
        if self._mode is not None:
            self._mode.track_pointer(event)
        coords = self.mouse_position(event.mouse_x, event.mouse_y)
        self._cursor = self.pick(coords)
        if self._cursor is None:
            return {'PASS_THROUGH'}
        radius = self.radius_at(context, coords)
        if not self._patch.contains(self._cursor):
            if self._pushed:
                self.report({'INFO'}, "Start the drag inside the outlined simulation area")
                return {'RUNNING_MODAL'}
            try:
                with wait_cursor(context.window):
                    center = self.anchor(interaction.viewport_center(self._area, self._region))
                    patch = live.Patch(context, self._object, self._cursor, radius, self._effective_depth, center=center)
                    worker = live.Worker(patch)
            except snow.ShakerError as error:
                self.report({'WARNING'}, str(error))
                return {'RUNNING_MODAL'}
            self.restore()
            self._worker.close()
            self._patch, self._worker = patch, worker
            self._grain_sprites = None
        self._park = self._goal = self._patch.target(self._cursor)
        self._blade_width = max(radius, self._cell * 0.76) * self._patch.scale * live.SHOVEL_WIDTH_FRACTION
        self._painting = True
        return {'RUNNING_MODAL'}

    def end_drag(self, context):
        return {'RUNNING_MODAL'}

    def paint(self):
        if self._cursor is not None:
            target = self._patch.target(self._cursor)
            if sum((x - y)**2 for x, y in zip(target, self._goal)) > 0.018**2:
                self._pushed = True
                self._goal = target

    def step_worker(self):
        if self._park is not None:
            self._worker.send(live.PARK, self._park)
            self._park = None
        else:
            command = live.SETTLE if self._ending else (live.PUSH if self._pushed else live.STEP)
            self._worker.send(command, self._goal, blade_width=self._blade_width)

    def preview_grains(self):
        if self._draft is None:
            patch = self._patch
            patch.cut()
            draft = new_mesh(patch.hits, patch.cell, self._stored_depth, patch.seed, patch.min_patch, patch.coverage)
            original = self._object.data
            self._draft = draft if draft is not None else bpy.data.meshes.new("Live Shovel Preview")
            self._original = original
            for material in original.materials:
                self._draft.materials.append(material)
            self._object.data = self._draft
        grains = self.world_grains(np.asarray(self._positions, dtype=np.float32))
        self._grain_sprites = billboards.upload(grains)
        self._area.tag_redraw()

    def draw_grains(self):
        if bpy.context.area == self._area:
            billboards.draw(self._view, (self._grain_sprites, billboards.GRAINS, self._sprite_size))

    def restore(self):
        if self._draft is not None:
            try:
                if self._object.data == self._draft:
                    self._object.data = self._original
            except ReferenceError:
                pass
            if self._draft.users == 0:
                bpy.data.meshes.remove(self._draft)
            self._draft = self._original = None

    def cancel(self, context):
        self.restore()
        mode = interaction.active_mode(context)
        if mode is not None and mode is self._mode and mode.session is self:
            mode.session = None
            if mode.mode == self.brush_mode:
                mode.stop()
        super().cancel(context)

    def finish(self, context):
        try:
            valid = is_preview(self._object) and self._object.matrix_world == self._matrix
        except ReferenceError:
            valid = False
        if not valid or (self._draft is not None and self._object.data != self._draft):
            raise snow.ShakerError("The Snow Preview changed during the live shovel session")
        self.restore()
        patch = self._patch
        placed = patch.deposit(self._positions)
        try:
            tree, _ = snow.scene_geometry(context, False)
        except snow.ShakerError:
            tree = None
        if tree is not None:
            snow.fill_supported_gaps(patch.hits, tree, patch.cell, SNOW_SLOPE, self._matrix, around=placed)
        args = (patch.hits, patch.cell, self._stored_depth, patch.seed, patch.min_patch, patch.coverage)
        mesh = new_mesh(*args)
        if mesh is None:
            raise snow.ShakerError("The live stroke left too little snow to form a mesh")
        replace_preview_mesh(self._object, mesh, snow.store_hits(*args))
        self.report({'INFO'}, "Live Shovel rebuilt the Snow Preview")


class SNOWSHAKER_OT_live_snowfall(LiveBrush, SnowfallBrush, bpy.types.Operator):
    bl_idname = "snow_shaker.live_snowfall"
    bl_label = "Live Snowfall"
    bl_description = "Let Nebula drop and settle snow on nearby exposed surfaces, then release to build the mesh"
    bl_options = {'UNDO'}
    brush_mode = 'LIVE_SNOW'

    def start_stroke(self, context):
        radius = self.setup_landing(context)
        depth, existing = self._depth, None
        if self._merge_target is not None:
            existing = self._merge_target[snow.PREVIEW]
            modifier = self._merge_target.modifiers.get(snow.SMOOTH)
            if surface.is_surface(modifier):
                depth = max(0.00005, surface.modifier_input(modifier, "Snow Depth").value)
        self._falling_sprites = None
        center = self.pick(interaction.viewport_center(self._area, self._region))
        with wait_cursor(context.window):
            self._patch = live.SnowfallPatch(self._tree, self._landing_frame, self._cursor, radius,
                                            self._cell, depth, SNOW_SLOPE, existing, center=center)
            self._field = np.frombuffer(self._patch.terrain, dtype='<f4').reshape(live.RESOLUTION, live.RESOLUTION)
            self._emit_count = min(72, max(12, int(0.39 * (self._patch.radius / self._cell)**2)))
            self.start_worker(context, self._landing_frame)
        self._moved = True

    def paint(self):
        """The simulation timer emits at the current brush position."""

    def step_worker(self):
        if self._ending:
            self._worker.send(live.SETTLE)
            return
        count = min(self._emit_count, self._worker.capacity - self._worker.count)
        particles = self._patch.emit(self._cursor, count)
        self._worker.send(live.EMIT if particles else live.STEP, particles=particles)

    def preview_grains(self):
        points = np.asarray(self._positions, dtype=np.float32)
        indices = np.rint(points[:, (0, 2)] * ((live.RESOLUTION - 3) / self._patch.domain) + 1)
        i, j = np.clip(indices.astype(np.int32), 0, live.RESOLUTION - 1).T
        falling = points[:, 1] > self._field[j, i] + 0.12
        grains = self.world_grains(points)
        grains[:, 3] = np.arange(len(points), dtype=np.float32) * 0.618034 % 1.0
        self._grain_sprites = billboards.upload(grains[~falling])
        self._falling_sprites = billboards.upload(grains[falling])
        self._area.tag_redraw()

    def draw_grains(self):
        if bpy.context.area == self._area:
            billboards.draw(self._view, (self._grain_sprites, billboards.GRAINS, self._sprite_size),
                            (self._falling_sprites, billboards.FALLING, self._radius * 0.053))

    def finish(self, context):
        self.commit_deposits(context, self._patch.deposits(self._positions), amount_limit=None)

    def cancel(self, context):
        self._falling_sprites = None
        super().cancel(context)


class SNOWSHAKER_OT_adjust_preview(bpy.types.Operator):
    bl_idname = "snow_shaker.adjust_preview"
    bl_label = "Adjust Snow Preview"
    bl_description = "Adjust the selected snow preview while keeping its original deposits and shovel edits"
    bl_options = {'UNDO'}

    depth: FloatProperty(
        name="Snow Depth", description="Typical thickness of the deposited snow",
        default=0.14, min=0.00005, soft_max=2.0, subtype='DISTANCE',
    )
    coverage: FloatProperty(
        name="Retained Coverage", description="How much of the original deposited footprint to keep",
        default=1.0, min=0.0, max=1.0, subtype='FACTOR',
    )
    fill_gaps: BoolProperty(
        name="Fill Gaps & Round Edges", description="Rebuild the mesh and close small gaps where a surface supports the snow",
        options={'SKIP_SAVE'},
    )
    min_patch: IntProperty(
        name="Min Patch Size", description="Minimum number of connected grains in a patch of snow",
        default=snow.DEFAULT_MIN_PATCH, min=1, max=200, soft_max=24,
    )
    seed: IntProperty(name="Variation Seed", description="Variation in thickness and retained coverage", min=0)
    smoothing: IntProperty(
        name="Smoothing Levels", description="Subdivision levels used to round the snow",
        default=1, min=0, max=6, soft_max=2,
    )
    advanced: BoolProperty(name="More Settings", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and is_preview(context.active_object)

    def invoke(self, context, event):
        obj = context.active_object
        state = obj[snow.PREVIEW]
        self.depth, self.seed = state["depth"], state["seed"]
        self.min_patch, self.coverage = state.get("min_patch", 1), state.get("coverage", 1.0)
        modifier = obj.modifiers.get(snow.SMOOTH)
        if surface.is_surface(modifier):
            self.depth = surface.modifier_input(modifier, "Snow Depth").value
            self.smoothing = surface.modifier_input(modifier, "Smoothing").value
        else:
            self.smoothing = modifier.levels if modifier is not None else 0
        return context.window_manager.invoke_props_dialog(self, width=350, confirm_text="Apply Changes")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "depth")
        layout.prop(self, "coverage")
        fill_row = layout.row()
        fill_row.use_property_split = False
        fill_row.prop(self, "fill_gaps")
        row = layout.row()
        row.use_property_split = False
        row.prop(self, "advanced", icon='TRIA_DOWN' if self.advanced else 'TRIA_RIGHT', emboss=False)
        if self.advanced:
            layout.prop(self, "min_patch")
            layout.prop(self, "seed")
            layout.prop(self, "smoothing")

    def execute(self, context):
        obj = context.active_object
        state = obj[snow.PREVIEW]
        before = (state["depth"], state["seed"], state.get("min_patch", 1), state.get("coverage", 1.0))
        after = (self.depth, self.seed, self.min_patch, self.coverage)
        with wait_cursor(context.window):
            if self.fill_gaps:
                try:
                    tree, _ = snow.scene_geometry(context, False)
                except snow.ShakerError:
                    tree = None
                rebuild_preview(obj, *after, gap_tree=tree)
            elif after != before:
                if before[1:] == after[1:] and surface.is_surface(obj.modifiers.get(snow.SMOOTH)):
                    state["depth"] = self.depth
                    set_surface_depth(obj, self.depth)
                else:
                    rebuild_preview(obj, *after)
            set_smoothing(obj, self.smoothing)
        if not obj.data.polygons:
            self.report({'INFO'}, "Preview is hidden. Increase Retained Coverage or lower Min Patch Size to reveal it")
        else:
            self.report({'INFO'}, "Updated the Snow Preview")
        return {'FINISHED'}


class SNOWSHAKER_OT_clean_preview(bpy.types.Operator):
    bl_idname = "snow_shaker.clean_preview"
    bl_label = "Clean Loose Snow"
    bl_description = "Hide small disconnected snow patches on selected previews"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and any(is_preview(obj) for obj in context.selected_objects)

    def execute(self, context):
        target = snow.DEFAULT_MIN_PATCH
        removed = 0
        updated = False
        with wait_cursor(context.window):
            for obj in context.selected_objects:
                if not is_preview(obj):
                    continue
                state = obj[snow.PREVIEW]
                if target <= state.get("min_patch", 1):
                    continue
                removed += rebuild_preview(obj, state["depth"], state["seed"], target, state.get("coverage", 1.0))
                updated = True
        if updated:
            self.report({'INFO'}, f"Hidden {removed} loose deposits. Adjust Snow Preview to change the cutoff")
            return {'FINISHED'}
        self.report({'INFO'}, "Selected previews already use this cutoff or a higher one")
        return {'CANCELLED'}


class SNOWSHAKER_OT_bake_snow(bpy.types.Operator):
    bl_idname = "snow_shaker.bake_snow"
    bl_label = "Bake & UV Unwrap"
    bl_description = "Apply Snow Shaker smoothing and create packed UVs on selected snow previews"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and any(is_preview(obj) and obj.data.polygons for obj in context.selected_objects)

    def execute(self, context):
        selected = tuple(context.selected_objects)
        active = context.view_layer.objects.active
        previews = [obj for obj in selected if is_preview(obj) and obj.data.polygons]
        baked = 0
        with wait_cursor(context.window):
            try:
                for obj in selected:
                    obj.select_set(False)
                for obj in previews:
                    obj.select_set(True)
                    context.view_layer.objects.active = obj
                    try:
                        if obj.data.users > 1:
                            obj.data = obj.data.copy()
                        modifier = obj.modifiers.get(snow.SMOOTH)
                        if surface.is_surface(modifier) and (
                            surface.removes_bottom(modifier) or surface.has_multiple_shells(obj.data)
                        ):
                            apply_snow_modifier(modifier)
                            modifier = None
                        bpy.ops.object.mode_set(mode='EDIT')
                        try:
                            bpy.ops.mesh.select_all(action='SELECT')
                            result = bpy.ops.uv.smart_project(island_margin=0.025)
                        finally:
                            bpy.ops.object.mode_set(mode='OBJECT')
                        if 'FINISHED' not in result or not obj.data.uv_layers:
                            raise RuntimeError("Blender could not create UVs")
                        if modifier is not None:
                            apply_snow_modifier(modifier)
                        del obj[snow.PREVIEW]
                        if obj.name.startswith("Snow Preview"):
                            obj.name = obj.name.replace("Snow Preview", "Snow Mesh", 1)
                        baked += 1
                    except RuntimeError as error:
                        self.report({'WARNING'}, f"{obj.name}: {error}")
                    finally:
                        obj.select_set(False)
            finally:
                for obj in selected:
                    obj.select_set(True)
                context.view_layer.objects.active = active
        if not baked:
            return {'CANCELLED'}
        self.report({'INFO'}, f"Baked and unwrapped {baked} snow mesh{'es' if baked != 1 else ''}")
        return {'FINISHED'}


def apply_snow_modifier(modifier):
    if 'FINISHED' not in bpy.ops.object.modifier_apply(modifier=modifier.name):
        raise RuntimeError("Blender could not apply the snow surface")


class SNOWSHAKER_PT_tools(bpy.types.Panel):
    bl_label = "Snow Shaker"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Snow Shaker"

    def draw(self, context):
        layout = self.layout
        active = interaction.active_mode(context)
        brushes = layout.column(align=True)
        brushes.enabled = context.mode == 'OBJECT'
        brushes.scale_y = 1.15
        brushes.operator_context = 'INVOKE_DEFAULT'
        for key, name, icon, _ in interaction.BRUSHES:
            row = brushes.row(align=True)
            enabled = active is not None and active.mode == key
            if key != 'SNOW':
                row.enabled = enabled or getattr(bpy.ops.snow_shaker, interaction.OPERATORS[key]).poll()
            row.operator(interaction.SNOWSHAKER_OT_toggle_brush.bl_idname, text=name, icon=icon,
                         depress=enabled).mode = key
        if active is not None:
            layout.label(text="F to resize")
            layout.label(text="Enter to finish")
            layout.label(text="Esc / RMB to cancel")
        layout.separator()
        layout.operator("snow_shaker.shake_scene", icon='RESTRICT_SELECT_OFF')
        layout.separator()
        edit = layout.column(align=True)
        edit.operator("snow_shaker.adjust_preview", text="Adjust Snow", icon='MODIFIER')
        if any(is_preview(obj) and obj[snow.PREVIEW].get("min_patch", 1) < snow.DEFAULT_MIN_PATCH
               for obj in context.selected_objects):
            edit.operator("snow_shaker.clean_preview", icon='MESH_DATA')
        edit.operator("snow_shaker.bake_snow", icon='UV')


CLASSES = (
    SnowShakerSettings,
    SNOWSHAKER_OT_shake_scene,
    SNOWSHAKER_OT_brush_snow,
    SNOWSHAKER_OT_live_snowfall,
    SNOWSHAKER_OT_shovel_snow,
    SNOWSHAKER_OT_live_shovel,
    SNOWSHAKER_OT_adjust_preview,
    SNOWSHAKER_OT_clean_preview,
    SNOWSHAKER_OT_bake_snow,
    interaction.SNOWSHAKER_OT_toggle_brush,
    SNOWSHAKER_PT_tools,
)


@persistent
def initialize_scene(_=None):
    surface.upgrade_surface_groups()
    manager = bpy.context.window_manager
    for window in manager.windows if manager is not None else ():
        tool = window.workspace.tools.from_space_view3d_mode('OBJECT', create=False)
        if tool is None or tool.idname not in {"snow_shaker.paint", "snow_shaker.shovel"}:
            continue
        area = next((area for area in window.screen.areas if area.type == 'VIEW_3D'), None)
        if area is not None:
            region = next(region for region in area.regions if region.type == 'WINDOW')
            with bpy.context.temp_override(window=window, area=area, region=region):
                bpy.ops.wm.tool_set_by_id(name="builtin.select_box")


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.snow_shaker = PointerProperty(type=SnowShakerSettings)
    bpy.app.handlers.load_pre.append(stop_live_strokes)
    bpy.app.handlers.save_pre.append(stop_live_strokes)
    bpy.app.handlers.load_pre.append(interaction.stop_all_modes)
    bpy.app.handlers.load_post.append(initialize_scene)
    bpy.app.timers.register(initialize_scene, first_interval=0.0)


def unregister():
    stop_live_strokes()
    interaction.stop_all_modes()
    bpy.app.handlers.load_pre.remove(stop_live_strokes)
    bpy.app.handlers.save_pre.remove(stop_live_strokes)
    bpy.app.handlers.load_pre.remove(interaction.stop_all_modes)
    bpy.app.handlers.load_post.remove(initialize_scene)
    if bpy.app.timers.is_registered(initialize_scene):
        bpy.app.timers.unregister(initialize_scene)
    del bpy.types.Scene.snow_shaker
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    billboards.program.cache_clear()
