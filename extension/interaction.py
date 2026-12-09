# SPDX-License-Identifier: GPL-3.0-or-later

"""Sidebar brush modes and their viewport input."""

import bpy
from bpy.app.handlers import persistent
from bpy.props import EnumProperty
from gpu_extras.presets import draw_circle_2d

BRUSHES = (
    ('SNOW', "Brush Snow", 'BRUSH_DATA', (0.76, 0.91, 1.0, 1.0)),
    ('LIVE_SNOW', "Live Snowfall", 'FORCE_TURBULENCE', (0.55, 0.89, 1.0, 1.0)),
    ('SHOVEL', "Shovel Snow", 'MOD_DISPLACE', (1.0, 0.65, 0.34, 1.0)),
    ('LIVE_SHOVEL', "Live Shovel", 'FORCE_VORTEX', (0.50, 0.96, 0.81, 1.0)),
)
OPERATORS = {'SNOW': "brush_snow", 'LIVE_SNOW': "live_snowfall",
             'SHOVEL': "shovel_snow", 'LIVE_SHOVEL': "live_shovel"}
CONFIRM_KEYS = {'RET', 'NUMPAD_ENTER'}
CANCEL_KEYS = {'ESC', 'RIGHTMOUSE'}
EXIT_KEYS = CONFIRM_KEYS | CANCEL_KEYS
MODES = {}


def active_mode(context):
    window = context.window
    mode = MODES.get(window.as_pointer()) if window is not None else None
    return mode if mode is not None and mode.area == context.area else None


@persistent
def stop_all_modes(_=None):
    for mode in tuple(MODES.values()):
        mode.stop()


def contains(region, x, y):
    return region.width > 1 and region.height > 1 and (
        region.x <= x < region.x + region.width and region.y <= y < region.y + region.height)


class SNOWSHAKER_OT_toggle_brush(bpy.types.Operator):
    bl_idname = "snow_shaker.toggle_brush"
    bl_label = "Toggle Snow Shaker Brush"
    bl_description = "Turn this brush on or off. Enter finishes, Esc or right-click cancels"
    bl_options = {'INTERNAL', 'MODAL_PRIORITY'}

    mode: EnumProperty(items=[(key, name, "") for key, name, _, _ in BRUSHES])

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        key = context.window.as_pointer()
        current = MODES.get(key)
        if current is not None and current.area == context.area and current.mode == self.mode:
            current.stop()
            return {'FINISHED'}
        if self.mode != 'SNOW' and not getattr(bpy.ops.snow_shaker, OPERATORS[self.mode]).poll():
            message = ("Live Snowfall requires the Windows x64 build and a Vulkan 1.2 GPU"
                       if self.mode == 'LIVE_SNOW' else "Select a snow preview to shovel")
            self.report({'WARNING'}, message)
            return {'CANCELLED'}
        if current is not None:
            if current.area == context.area:
                current.mode = self.mode
                current.show_status()
                context.area.tag_redraw()
                return {'FINISHED'}
            current.stop()

        self.window = context.window
        self.window_key = key
        self.workspace = context.workspace
        self.area = context.area
        self.pointer = None
        self.stroke_start = None
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_cursor, (), 'WINDOW', 'POST_PIXEL')
        MODES[key] = self
        self.show_status()
        context.area.tag_redraw()
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def show_status(self):
        name = next(name for key, name, _, _ in BRUSHES if self.mode == key)
        self.workspace.status_text_set(f"{name}   •   F Resize   •   Enter Finish   •   Esc / RMB Cancel")

    def stop(self):
        if MODES.get(self.window_key) is self:
            del MODES[self.window_key]
        if self.handler is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handler, 'WINDOW')
            self.handler = None
            try:
                self.workspace.status_text_set(None)
                self.area.tag_redraw()
            except ReferenceError:
                pass

    def cancel(self, context):
        self.stop()

    def canvas_region(self, x, y):
        for region in self.area.regions:
            if region.type != 'WINDOW' and contains(region, x, y):
                return None
        return next((region for region in self.area.regions if region.type == 'WINDOW'
                     and contains(region, x, y)), None)

    def draw_cursor(self):
        context = bpy.context
        if context.window != self.window or context.area != self.area or self.pointer is None:
            return
        region = self.canvas_region(*self.pointer)
        if region is None or region != context.region:
            return
        if any(op.bl_idname == "WM_OT_radial_control" for op in self.window.modal_operators):
            return
        radius = context.scene.snow_shaker.brush_radius
        xy = (self.pointer[0] - region.x, self.pointer[1] - region.y)
        color = next(color for key, _, _, color in BRUSHES if self.mode == key)
        draw_circle_2d(xy, (0.12, 0.15, 0.20, 0.88), radius + 1, segments=48)
        draw_circle_2d(xy, color, radius, segments=48)

    def modal(self, context, event):
        if self.handler is None:
            return {'FINISHED', 'PASS_THROUGH'}
        if (context.mode != 'OBJECT' or not any(area == self.area for area in self.window.screen.areas)
                or self.area.type != 'VIEW_3D'):
            self.stop()
            return {'FINISHED', 'PASS_THROUGH'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            self.pointer = (event.mouse_x, event.mouse_y)
            self.area.tag_redraw()
            return {'PASS_THROUGH'}
        if event.value != 'PRESS' or event.type not in EXIT_KEYS | {'F', 'LEFTMOUSE'}:
            return {'PASS_THROUGH'}

        region = self.canvas_region(event.mouse_x, event.mouse_y)
        busy = any(op.bl_idname != "SNOW_SHAKER_OT_toggle_brush" for op in self.window.modal_operators)
        if event.type in EXIT_KEYS:
            self.stop()
            return {'FINISHED', 'PASS_THROUGH'} if busy or region is None else {'FINISHED'}
        if busy or region is None or event.shift or event.ctrl or event.alt or event.oskey:
            return {'PASS_THROUGH'}
        with context.temp_override(window=self.window, area=self.area, region=region):
            if event.type == 'F':
                bpy.ops.wm.radial_control('INVOKE_DEFAULT', data_path_primary="scene.snow_shaker.brush_radius")
                return {'RUNNING_MODAL'}
            operator = getattr(bpy.ops.snow_shaker, OPERATORS[self.mode])
            if operator.poll():
                self.stroke_start = (event.mouse_x, event.mouse_y)
                try:
                    operator('INVOKE_DEFAULT')
                finally:
                    self.stroke_start = None
                return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}
