# SPDX-License-Identifier: GPL-3.0-or-later

"""Geometry Nodes used by the live snow surface."""

import bmesh
import bpy
from bpy.app.handlers import persistent

SURFACE_GROUP = "Snow Shaker Surface"
SUPPORT = "snow_support_z"
THICKNESS = "snow_depth_factor"
REMOVE_BOTTOM = "Remove Bottom"


def node_group():
    group = next((item for item in bpy.data.node_groups if item.get("snow_shaker_surface")), None)
    if group is not None:
        add_bottom_option(group)
        fuse_contacts(group)
        return group
    group = bpy.data.node_groups.new(SURFACE_GROUP, 'GeometryNodeTree')
    group["snow_shaker_surface"] = True
    interface = group.interface
    interface.new_socket(name="Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    depth = interface.new_socket(name="Snow Depth", in_out='INPUT', socket_type='NodeSocketFloat')
    depth.default_value, depth.min_value, depth.max_value = 0.14, 0.00005, 100000.0
    depth.subtype = 'DISTANCE'
    level = interface.new_socket(name="Smoothing", in_out='INPUT', socket_type='NodeSocketInt')
    level.default_value, level.min_value, level.max_value = 1, 0, 6
    interface.new_socket(name="Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')

    nodes, links = group.nodes, group.links
    start = nodes.new('NodeGroupInput')
    start.location = (-750, 230)
    position = nodes.new('GeometryNodeInputPosition')
    position.location = (-750, -40)
    axes = nodes.new('ShaderNodeSeparateXYZ')
    axes.location = (-550, -40)
    links.new(position.outputs["Position"], axes.inputs["Vector"])
    support = nodes.new('GeometryNodeInputNamedAttribute')
    support.data_type, support.location = 'FLOAT', (-750, -270)
    support.inputs["Name"].default_value = SUPPORT
    weight = nodes.new('GeometryNodeInputNamedAttribute')
    weight.data_type, weight.location = 'FLOAT', (-750, -500)
    weight.inputs["Name"].default_value = THICKNESS
    thickness = nodes.new('ShaderNodeMath')
    thickness.operation, thickness.location = 'MULTIPLY', (-540, -440)
    links.new(weight.outputs["Attribute"], thickness.inputs[0])
    links.new(start.outputs["Snow Depth"], thickness.inputs[1])
    height = nodes.new('ShaderNodeMath')
    height.operation, height.location = 'ADD', (-320, -240)
    links.new(support.outputs["Attribute"], height.inputs[0])
    links.new(thickness.outputs[0], height.inputs[1])
    combine = nodes.new('ShaderNodeCombineXYZ')
    combine.location = (-100, -40)
    for axis in ("X", "Y"):
        links.new(axes.outputs[axis], combine.inputs[axis])
    links.new(height.outputs[0], combine.inputs["Z"])
    place = nodes.new('GeometryNodeSetPosition')
    place.location = (100, 230)
    links.new(start.outputs["Geometry"], place.inputs["Geometry"])
    links.new(combine.outputs["Vector"], place.inputs["Position"])
    smooth = nodes.new('GeometryNodeSubdivisionSurface')
    smooth.location = (310, 230)
    links.new(place.outputs["Geometry"], smooth.inputs["Mesh"])
    links.new(start.outputs["Smoothing"], smooth.inputs["Level"])
    output = nodes.new('NodeGroupOutput')
    output.location = (530, 230)
    links.new(smooth.outputs["Mesh"], output.inputs["Geometry"])
    add_bottom_option(group)
    fuse_contacts(group)
    return group


def add_bottom_option(group):
    if group.library is not None or any(item.name == REMOVE_BOTTOM for item in group.interface.items_tree):
        return
    nodes, links = group.nodes, group.links
    start = next((node for node in nodes if node.bl_idname == 'NodeGroupInput'), None)
    smooth = next((node for node in nodes if node.bl_idname == 'GeometryNodeSubdivisionSurface'), None)
    weight = next((node for node in nodes if node.bl_idname == 'GeometryNodeInputNamedAttribute'
                   and node.inputs["Name"].default_value == THICKNESS), None)
    if start is None or smooth is None or weight is None or not smooth.inputs["Mesh"].is_linked:
        return

    remove = group.interface.new_socket(name=REMOVE_BOTTOM, in_out='INPUT', socket_type='NodeSocketBool')
    remove.default_value = False
    remove.description = "Remove the underside while keeping the snow's top and side walls"
    bottom_vertex = nodes.new('ShaderNodeMath')
    bottom_vertex.operation = 'LESS_THAN'
    bottom_vertex.label = "Below the snow contact surface"
    bottom_vertex.location = (-540, -670)
    bottom_vertex.inputs[1].default_value = 0.0
    links.new(weight.outputs["Attribute"], bottom_vertex.inputs[0])

    points = nodes.new('GeometryNodeFieldOnDomain')
    points.data_type, points.domain = 'FLOAT', 'POINT'
    points.location = (-320, -670)
    links.new(bottom_vertex.outputs[0], points.inputs["Value"])
    all_bottom = nodes.new('ShaderNodeMath')
    all_bottom.operation = 'GREATER_THAN'
    all_bottom.label = "Every vertex belongs to the underside"
    all_bottom.location = (-100, -670)
    all_bottom.inputs[1].default_value = 0.999
    links.new(points.outputs["Value"], all_bottom.inputs[0])
    enabled = nodes.new('FunctionNodeBooleanMath')
    enabled.operation = 'AND'
    enabled.location = (110, -530)
    links.new(start.outputs[REMOVE_BOTTOM], enabled.inputs[0])
    links.new(all_bottom.outputs[0], enabled.inputs[1])

    remove_faces = nodes.new('GeometryNodeDeleteGeometry')
    remove_faces.domain, remove_faces.mode = 'FACE', 'ALL'
    remove_faces.location = smooth.location.copy()
    links.new(smooth.inputs["Mesh"].links[0].from_socket, remove_faces.inputs["Geometry"])
    links.new(enabled.outputs["Boolean"], remove_faces.inputs["Selection"])
    links.new(remove_faces.outputs["Geometry"], smooth.inputs["Mesh"])
    smooth.location.x += 220
    for node in nodes:
        if node.bl_idname == 'NodeGroupOutput':
            node.location.x += 220


def fuse_contacts(group):
    if group.library is not None or any(node.get("snow_shaker_fuse") for node in group.nodes):
        return
    nodes, links = group.nodes, group.links
    place = next((node for node in nodes if node.bl_idname == 'GeometryNodeSetPosition'), None)
    if place is None:
        return
    downstream = next((link.to_socket for link in place.outputs["Geometry"].links
                       if link.to_node.bl_idname in {'GeometryNodeDeleteGeometry', 'GeometryNodeSubdivisionSurface'}), None)
    if downstream is None:
        return

    islands = nodes.new('GeometryNodeInputMeshIsland')
    islands.location = (100, 30)
    split = nodes.new('GeometryNodeSplitToInstances')
    split.location = (310, 230)
    fuse = nodes.new('GeometryNodeMeshBoolean')
    fuse.location = (530, 230)
    fuse.label = "Fuse Touching Snow"
    fuse.operation = 'UNION'
    fuse.solver = 'MANIFOLD'
    fuse["snow_shaker_fuse"] = True
    edge_faces = nodes.new('GeometryNodeInputMeshEdgeNeighbors')
    edge_faces.location = (100, -190)
    open_edge = nodes.new('FunctionNodeCompare')
    open_edge.data_type, open_edge.operation = 'INT', 'NOT_EQUAL'
    open_edge.location = (295, -180)
    open_edge.inputs["B"].default_value = 2
    single_shell = nodes.new('FunctionNodeCompare')
    single_shell.data_type, single_shell.operation = 'INT', 'LESS_EQUAL'
    single_shell.location = (295, 15)
    single_shell.inputs["B"].default_value = 1
    bypass = nodes.new('FunctionNodeBooleanMath')
    bypass.operation = 'OR'
    bypass.location = (495, 20)
    bypass_stats = nodes.new('GeometryNodeAttributeStatistic')
    bypass_stats.data_type, bypass_stats.domain = 'FLOAT', 'EDGE'
    bypass_stats.location = (670, 20)
    select = nodes.new('GeometryNodeSwitch')
    select.input_type = 'GEOMETRY'
    select.label = "Keep Open Meshes Editable"
    select.location = (900, 230)
    links.new(place.outputs["Geometry"], split.inputs["Geometry"])
    links.new(islands.outputs["Island Index"], split.inputs["Group ID"])
    links.new(split.outputs["Instances"], fuse.inputs["Mesh"])
    links.new(edge_faces.outputs["Face Count"], open_edge.inputs["A"])
    links.new(islands.outputs["Island Count"], single_shell.inputs["A"])
    links.new(single_shell.outputs["Result"], bypass.inputs[0])
    links.new(open_edge.outputs["Result"], bypass.inputs[1])
    links.new(place.outputs["Geometry"], bypass_stats.inputs["Geometry"])
    links.new(bypass.outputs["Boolean"], bypass_stats.inputs["Attribute"])
    links.new(bypass_stats.outputs["Max"], select.inputs["Switch"])
    links.new(fuse.outputs["Mesh"], select.inputs["False"])
    links.new(place.outputs["Geometry"], select.inputs["True"])
    links.new(select.outputs[0], downstream)
    for node in nodes:
        if node not in {islands, split, fuse, edge_faces, open_edge, single_shell, bypass, bypass_stats, select} and node.location.x >= 310:
            node.location.x += 820


@persistent
def upgrade_surface_groups(_=None):
    for group in bpy.data.node_groups:
        if group.get("snow_shaker_surface"):
            add_bottom_option(group)
            fuse_contacts(group)


def modifier_input(modifier, label):
    identifier = next(socket.identifier for socket in modifier.node_group.interface.items_tree
                      if socket.item_type == 'SOCKET' and socket.in_out == 'INPUT' and socket.name == label)
    return getattr(modifier.properties.inputs, identifier)


def is_surface(modifier):
    return modifier is not None and modifier.type == 'NODES' and modifier.node_group is not None and bool(
        modifier.node_group.get("snow_shaker_surface"))


def removes_bottom(modifier):
    return is_surface(modifier) and any(
        item.name == REMOVE_BOTTOM for item in modifier.node_group.interface.items_tree
    ) and modifier_input(modifier, REMOVE_BOTTOM).value


def has_multiple_shells(mesh):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if not bm.verts:
            return False
        first = next(iter(bm.verts))
        visited, pending = {first}, [first]
        while pending:
            vert = pending.pop()
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if other not in visited:
                    visited.add(other)
                    pending.append(other)
        return len(visited) < len(bm.verts)
    finally:
        bm.free()
