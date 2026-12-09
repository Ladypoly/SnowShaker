"""Exercise the sidebar brush modes and native resize in Blender 5.3."""

import importlib
import traceback

import addon_utils
import bpy
from bl_ui.space_toolsystem_common import ToolSelectPanelHelper
from bpy_extras import view3d_utils
from mathutils import Quaternion, Vector


def check_viewport():
    name = "bl_ext.user_default.snow_shaker"
    assert addon_utils.enable(name, default_set=False)
    addon = importlib.import_module(name)
    tools = ToolSelectPanelHelper._tool_class_from_space_type('VIEW_3D')
    assert all(not tool.idname.startswith("snow_shaker.") for tool in tools._tools_flatten(tools._tools['OBJECT'])
               if tool is not None)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()
    bpy.ops.mesh.primitive_plane_add(size=10)
    plane = bpy.context.active_object
    settings = bpy.context.scene.snow_shaker
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    area.spaces.active.show_region_ui = True
    sidebar = next(r for r in area.regions if r.type == 'UI')
    view = area.spaces.active.region_3d
    view.view_rotation = Quaternion((1, 0, 0, 0))
    view.view_perspective = 'ORTHO'
    view.view_distance = 7
    area.tag_redraw()
    yield

    focus_x, focus_y = addon.interaction.viewport_center(area, region)
    x = region.x + round(focus_x)
    y = region.y + round(focus_y)

    def toggle(mode, expected='RUNNING_MODAL'):
        with bpy.context.temp_override(window=window, area=area, region=sidebar):
            assert bpy.ops.snow_shaker.toggle_brush('INVOKE_DEFAULT', mode=mode) == {expected}

    def check_mode(expected):
        with bpy.context.temp_override(window=window, area=area, region=sidebar):
            mode = addon.interaction.active_mode(bpy.context)
        assert (mode.mode if mode is not None else None) == expected
        if mode is not None:
            assert mode.canvas_region(sidebar.x + sidebar.width // 2, sidebar.y + sidebar.height // 2) is None

    def press(key, x_offset=0):
        window.event_simulate(type=key, value='PRESS', x=x + x_offset, y=y)

    def assert_viewport_center(stroke):
        actual = view3d_utils.location_3d_to_region_2d(region, view, stroke._area_frame @ stroke._patch.center)
        expected = Vector(addon.interaction.viewport_center(area, region))
        assert actual is not None and (actual - expected).length < 2.0, (actual, expected)

    def drag(offset=0):
        window.event_simulate(type='LEFTMOUSE', value='PRESS', x=x + offset, y=y)
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + offset + 15, y=y + 6)

    def release(offset=0):
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x + offset + 15, y=y + 6)

    def snow_count():
        return sum(bool(obj.get("snow_shaker")) for obj in bpy.context.scene.objects)

    toggle('SNOW')
    check_mode('SNOW')
    toggle('SNOW', 'FINISHED')
    check_mode(None)
    toggle('SNOW')
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    yield
    before_resize = settings.brush_radius
    press('F')
    yield
    assert any("radial_control" in op.bl_idname.lower() for op in window.modal_operators), "F did not start native resize"
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 88, y=y)
    yield
    press('RET', 88)
    yield
    assert settings.brush_radius != before_resize, "F did not update the brush radius"
    assert not any("radial_control" in op.bl_idname.lower() for op in window.modal_operators)
    check_mode(None)

    for key in ('ESC', 'RIGHTMOUSE'):
        toggle('SNOW')
        resize_confirmed = settings.brush_radius
        press('F')
        yield
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 21, y=y)
        yield
        press(key, 21)
        yield
        assert settings.brush_radius == resize_confirmed
        check_mode(None)
    settings.brush_radius = 58
    yield

    toggle('SNOW')
    drag()
    before_meshes = len(bpy.data.meshes)
    for _ in range(6):
        yield
    assert snow_count() == 0 and len(bpy.data.meshes) == before_meshes, "Painting allocated a mesh before release"
    release()
    for _ in range(20):
        if window.view_layer.objects.active != plane:
            break
        yield
    preview = window.view_layer.objects.active
    assert preview.get("snow_shaker_preview") and snow_count() == 1, "Brush did not create its final mesh"
    assert preview.modifiers[0].type == 'NODES'
    assert len(preview.data.polygons) > 24
    check_mode('SNOW')

    geometry = preview.data
    state = preview["snow_shaker_preview"]
    original_hits, cell = len(state["hits"]), state["cell"]
    settings.brush_radius = 42
    drag(offset=40)
    for _ in range(5):
        yield
    assert preview.data == geometry and snow_count() == 1, "Continuation altered the mesh while painting"
    press('RET', 40)
    for _ in range(20):
        if preview.data != geometry:
            break
        yield
    assert window.view_layer.objects.active == preview and snow_count() == 1
    assert len(preview["snow_shaker_preview"]["hits"]) > original_hits
    assert preview["snow_shaker_preview"]["cell"] == cell
    check_mode(None)
    release(offset=40)
    yield

    settings.brush_radius = 21
    toggle('SHOVEL')
    yield
    before_shovel = list(preview["snow_shaker_preview"]["hits"])[6::7]
    drag()
    yield
    assert list(preview["snow_shaker_preview"]["hits"])[6::7] == before_shovel
    release()
    yield
    amounts = list(preview["snow_shaker_preview"]["hits"])[6::7]
    assert min(amounts) == 0 and max(amounts) > 1, "Shovel did not clear and pile snow on release"
    check_mode('SHOVEL')

    before_abort = preview.data
    drag(offset=47)
    yield
    assert any("shovel_snow" in op.bl_idname.lower() for op in window.modal_operators)
    press('RIGHTMOUSE', 47)
    yield
    release(offset=47)
    yield
    assert preview.data == before_abort
    check_mode(None)

    toggle('SHOVEL')
    press('RIGHTMOUSE')
    yield
    check_mode(None)

    toggle('SHOVEL')
    toggle('SNOW', 'FINISHED')
    check_mode('SNOW')
    yield
    before_cancel = preview.data
    drag()
    for _ in range(4):
        yield
    press('RIGHTMOUSE')
    yield
    release()
    yield
    assert snow_count() == 1 and preview.data == before_cancel
    check_mode(None)

    for key in ('ESC', 'NUMPAD_ENTER', 'RIGHTMOUSE'):
        toggle('SNOW')
        press(key)
        yield
        check_mode(None)

    with bpy.context.temp_override(window=window, area=area, region=region):
        assert bpy.ops.snow_shaker.adjust_preview('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield
    window.event_simulate(type='ESC', value='PRESS', x=x, y=y)
    yield
    assert window.view_layer.objects.active == preview

    if addon.live.available():
        preview.hide_set(True)
        settings.brush_radius = 72
        location = view3d_utils.region_2d_to_location_3d(region, view, (x - region.x, y - region.y), Vector())
        edge = view3d_utils.region_2d_to_location_3d(
            region, view, (x - region.x + settings.brush_radius, y - region.y), Vector())
        radius = (edge - location).length
        px, py = location.x, location.y
        roof_height = radius * 0.61
        roof = bpy.data.objects.new("Snowfall Test Roof", bpy.data.meshes.new("Snowfall Test Roof"))
        bpy.context.scene.collection.objects.link(roof)
        roof.data.from_pydata([(px - radius * 1.5, py - radius, roof_height), (px, py - radius, roof_height),
                               (px, py + radius, roof_height), (px - radius * 1.5, py + radius, roof_height)],
                              [], [(0, 1, 2, 3)])
        window.view_layer.objects.active = plane
        initial_count = snow_count()
        yield

        toggle('LIVE_SNOW')
        drag()
        for _ in range(28):
            stroke = next(iter(addon.LIVE_STROKES), None)
            if stroke is not None and stroke._falling_sprites and stroke._grain_sprites:
                break
            yield
        assert stroke is not None and stroke._falling_sprites and stroke._grain_sprites
        assert_viewport_center(stroke)
        assert len(stroke._positions) > len(stroke._patch.particles), "Nebula did not emit additional flakes"
        assert snow_count() == initial_count, "Live Snowfall built a mesh before release"
        press('RIGHTMOUSE')
        yield
        assert not addon.LIVE_STROKES and snow_count() == initial_count
        check_mode(None)
        release()
        yield

        toggle('LIVE_SNOW')
        drag()
        for _ in range(8):
            yield
        release()
        for _ in range(36):
            if not addon.LIVE_STROKES:
                break
            yield
        live_preview = window.view_layer.objects.active
        assert not addon.LIVE_STROKES and addon.is_preview(live_preview)
        assert snow_count() == initial_count + 1 and len(live_preview.data.polygons) > 24
        landings = addon.snow.load_hits(live_preview[addon.snow.PREVIEW])
        heights = [hit.z for column in landings.values() for hit in column if hit.visible]
        assert min(heights) < roof_height * 0.1 and max(heights) > roof_height * 0.9, heights

        state = live_preview[addon.snow.PREVIEW]
        for column in landings.values():
            for hit in column:
                if hit.visible:
                    hit.amount = 3.35
        args = (landings, state["cell"], state["depth"], state["seed"], state["min_patch"], state["coverage"])
        addon.replace_preview_mesh(live_preview, addon.new_mesh(*args), addon.snow.store_hits(*args))
        old = live_preview.data
        drag(offset=33)
        for _ in range(6):
            yield
        press('RET', 33)
        for _ in range(36):
            if not addon.LIVE_STROKES:
                break
            yield
        check_mode(None)
        assert live_preview.data != old and snow_count() == initial_count + 1
        piled = addon.snow.load_hits(live_preview[addon.snow.PREVIEW])
        assert any(hit.amount > 3.45 for key, layers in piled.items() for hit in layers
                   if any(abs(hit.z - old_hit.z) < args[1] * 0.45 and old_hit.amount > 3.2
                          for old_hit in landings.get(key, ()))), "Live Snowfall stopped at the old thickness cap"
        release(offset=33)
        yield
        with bpy.context.temp_override(window=window, area=area, region=region):
            assert bpy.ops.snow_shaker.bake_snow() == {'FINISHED'}
        assert live_preview.data.uv_layers.active
        print("PASS: Nebula snowfall emission, roof and ground landings, repeat buildup, cancel, and UV bake", flush=True)
        live_preview.hide_set(True)
        roof.hide_set(True)

        # A fresh sloping sheet makes it possible to measure the shovel's displacement.
        source = bpy.data.objects.new("Slope Test", bpy.data.meshes.new("Slope Test"))
        bpy.context.scene.collection.objects.link(source)
        source.data.from_pydata([(-4, -4, 0.64), (4, -4, -0.64), (4, 4, -0.64), (-4, 4, 0.64)],
                                [], [(0, 1, 2, 3)])
        plane.hide_set(True)
        preview.hide_set(True)
        cell = 0.1
        layers = {(i, j): [addon.snow.Hit(-0.16 * (i + 0.5) * cell, 0.158, 0, 0.987)]
                  for i in range(-19, 20) for j in range(-16, 16)}
        with bpy.context.temp_override(window=window, area=area, region=region):
            preview = addon.preview_from_hits(bpy.context, layers, cell, 0.13, 1)
        settings.brush_radius = 55
        initial = list(preview[addon.snow.PREVIEW]["hits"])
        original_mesh = preview.data
        yield

        def wide_drag():
            window.event_simulate(type='LEFTMOUSE', value='PRESS', x=x - 38, y=y)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 72, y=y)

        toggle('LIVE_SHOVEL')
        stroke, = addon.LIVE_STROKES
        assert_viewport_center(stroke)
        first_center = stroke._patch.center.copy()
        for _ in range(32):
            if preview.data != original_mesh:
                break
            yield
        assert preview.data != original_mesh, "Live Shovel did not simulate as soon as it was enabled"
        assert addon.LIVE_STROKES and list(preview[addon.snow.PREVIEW]["hits"]) == initial
        press('F')
        yield
        assert any("radial_control" in op.bl_idname.lower() for op in window.modal_operators)
        press('LEFTMOUSE')
        yield
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)
        yield
        check_mode('LIVE_SHOVEL')
        wide_drag()
        yield
        with bpy.context.temp_override(window=window, area=area, region=region):
            mode = addon.interaction.active_mode(bpy.context)
        assert mode.pointer == (x + 72, y), "Live Shovel brush ring did not follow the drag"
        assert (stroke._patch.center - first_center).length < 0.001
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x + 72, y=y)
        yield
        worker = stroke._worker
        sent = worker.sent
        for _ in range(3):
            yield
        assert addon.LIVE_STROKES == {stroke} and stroke._worker is worker and not stroke._ending
        assert worker.sent > sent, "Simulation stopped stepping after mouse release"
        assert not stroke._painting
        assert stroke._grain_sprites[1] == len(stroke._positions) and stroke._positions != stroke._patch.particles
        press('RIGHTMOUSE')
        yield
        assert not addon.LIVE_STROKES and preview.data == original_mesh
        assert list(preview[addon.snow.PREVIEW]["hits"]) == initial
        check_mode(None)
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x + 72, y=y)
        yield

        view.view_location.x += 0.30
        area.tag_redraw()
        yield

        toggle('LIVE_SHOVEL')
        stroke, = addon.LIVE_STROKES
        assert_viewport_center(stroke)
        assert stroke._patch.center.x - first_center.x > 0.24
        wide_drag()
        yield
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x + 72, y=y)
        for _ in range(6):
            yield
        assert addon.LIVE_STROKES and list(preview[addon.snow.PREVIEW]["hits"]) == initial
        check_mode('LIVE_SHOVEL')
        press('RET')
        for _ in range(40):
            if not addon.LIVE_STROKES:
                break
            yield
        assert not addon.LIVE_STROKES and preview.data != original_mesh, "Live Shovel did not commit on Enter"
        settled = list(preview[addon.snow.PREVIEW]["hits"])
        amounts = settled[6::7]
        assert settled != initial and sum(amount < 0.5 for amount in amounts) >= 3 and max(amounts) > 1.15, (
            sorted(amounts)[:8], max(amounts))
        assert preview.modifiers.get(addon.snow.SMOOTH).type == 'NODES'
        check_mode(None)

        before_button = preview.data
        view.view_perspective = 'PERSP'
        area.tag_redraw()
        yield
        toggle('LIVE_SHOVEL')
        stroke, = addon.LIVE_STROKES
        assert_viewport_center(stroke)
        worker = stroke._worker
        for dy in (-24, 24):
            window.event_simulate(type='LEFTMOUSE', value='PRESS', x=x - 15, y=y + dy)
            window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 28, y=y + dy)
            yield
            window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x + 28, y=y + dy)
            yield
            assert addon.LIVE_STROKES == {stroke} and stroke._worker is worker and not stroke._ending
        toggle('LIVE_SHOVEL', 'FINISHED')
        assert stroke._ending
        for _ in range(40):
            if not addon.LIVE_STROKES:
                break
            yield
        yield
        check_mode(None)
        assert not addon.LIVE_STROKES and preview.data != before_button, "Live Shovel toggle did not commit"
        with bpy.context.temp_override(window=window, area=area, region=region):
            assert bpy.ops.snow_shaker.bake_snow() == {'FINISHED'}
        assert preview.data.uv_layers.active and addon.snow.PREVIEW not in preview
        print("PASS: Live Shovel follows drags, centers from the panned viewport, and applies on Enter or toggle", flush=True)


checks = check_viewport()


def step():
    try:
        next(checks)
        return 0.25
    except StopIteration:
        print("PASS: Sidebar toggles, native F resize, stroke merge, and right-click cancel", flush=True)
    except Exception:
        traceback.print_exc()
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(step, first_interval=2)
