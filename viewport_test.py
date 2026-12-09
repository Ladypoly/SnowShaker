"""Verify the native tools, F resize, and live mesh in Blender 5.3."""

import traceback

import addon_utils
import bpy
from mathutils import Quaternion


def check_viewport():
    assert addon_utils.enable("bl_ext.user_default.snow_shaker", default_set=False)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()
    bpy.ops.mesh.primitive_plane_add(size=10)
    plane = bpy.context.active_object
    settings = bpy.context.scene.snow_shaker
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    area.spaces.active.show_region_ui = True
    view = area.spaces.active.region_3d
    view.view_rotation = Quaternion((1, 0, 0, 0))
    view.view_perspective = 'ORTHO'
    view.view_distance = 7
    area.tag_redraw()
    yield

    x = region.x + region.width // 2
    y = region.y + region.height // 2

    def activate(name):
        with bpy.context.temp_override(window=window, area=area, region=region):
            assert bpy.ops.wm.tool_set_by_id(name=name) == {'FINISHED'}
        assert window.workspace.tools.from_space_view3d_mode('OBJECT').idname == name

    def invoke_binding(label, key):
        config = bpy.context.window_manager.keyconfigs.user
        keymap = config.keymaps[f"3D View Tool: Object, {label}"]
        binding = next(item for item in keymap.keymap_items if item.type == key and item.active)
        namespace, name = binding.idname.split(".")
        operator = getattr(getattr(bpy.ops, namespace), name)
        properties = dict(binding.properties.items())
        with bpy.context.temp_override(window=window, area=area, region=region):
            assert operator('INVOKE_DEFAULT', **properties) == {'RUNNING_MODAL'}

    def drafts():
        return [obj for obj in bpy.context.scene.objects
                if obj.get("snow_shaker") and not obj.get("snow_shaker_preview")]

    def drag():
        window.event_simulate(type='LEFTMOUSE', value='PRESS', x=x, y=y)
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 15, y=y + 6)

    def release():
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x + 15, y=y + 6)

    activate("snow_shaker.paint")
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    yield
    before_resize = settings.brush_radius
    # Hidden Windows test windows can receive simulated modal input without dispatching
    # tool hotkeys. Resolve the real active keymap before feeding the resize events.
    invoke_binding("Brush Snow", 'F')
    yield
    assert any("radial_control" in op.bl_idname.lower() for op in window.modal_operators), "F did not start native resize"
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 38, y=y)
    window.event_simulate(type='RET', value='PRESS', x=x + 38, y=y)
    yield
    assert settings.brush_radius != before_resize, "F did not update the brush radius"
    settings.brush_radius = 58
    yield

    invoke_binding("Brush Snow", 'LEFTMOUSE')
    drag()
    for _ in range(14):
        if drafts():
            break
        yield
    assert drafts() and window.view_layer.objects.active == plane, "No live mesh while painting"
    assert drafts()[0].modifiers[0].type == 'NODES'
    assert len(drafts()[0].data.polygons) > 24
    release()
    for _ in range(20):
        if window.view_layer.objects.active != plane:
            break
        yield
    preview = window.view_layer.objects.active
    assert preview.get("snow_shaker_preview") and not drafts(), "Brush did not finalize the live mesh"

    settings.brush_radius = 21
    activate("snow_shaker.shovel")
    yield
    before_shovel = list(preview["snow_shaker_preview"]["hits"])[6::7]
    invoke_binding("Shovel Snow", 'LEFTMOUSE')
    drag()
    yield
    assert list(preview["snow_shaker_preview"]["hits"])[6::7] == before_shovel
    release()
    yield
    amounts = list(preview["snow_shaker_preview"]["hits"])[6::7]
    assert min(amounts) == 0 and max(amounts) > 1, "Shovel did not clear and pile snow on release"

    activate("snow_shaker.paint")
    yield
    invoke_binding("Brush Snow", 'LEFTMOUSE')
    drag()
    for _ in range(14):
        if drafts():
            break
        yield
    assert drafts(), "Expected an in-progress preview before cancel"
    window.event_simulate(type='ESC', value='PRESS', x=x, y=y)
    yield
    release()
    yield
    assert sum(bool(obj.get("snow_shaker_preview")) for obj in bpy.context.scene.objects) == 1
    assert not drafts()

    with bpy.context.temp_override(window=window, area=area, region=region):
        assert bpy.ops.snow_shaker.adjust_preview('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield
    window.event_simulate(type='ESC', value='PRESS', x=x, y=y)
    yield
    assert window.view_layer.objects.active == preview


checks = check_viewport()


def step():
    try:
        next(checks)
        return 0.25
    except StopIteration:
        print("PASS: Native F resize, live Geometry Nodes, Shovel, and Adjust Snow", flush=True)
    except Exception:
        traceback.print_exc()
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(step, first_interval=2)
