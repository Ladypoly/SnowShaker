# SPDX-License-Identifier: GPL-3.0-or-later

"""Geometry Nodes used by the live snow surface."""

import bpy

SURFACE_GROUP = "Snow Shaker Surface"
SUPPORT = "snow_support_z"
THICKNESS = "snow_depth_factor"


def node_group():
    group = next((item for item in bpy.data.node_groups if item.get("snow_shaker_surface")), None)
    if group is not None:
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
    return group


def modifier_input(modifier, label):
    identifier = next(socket.identifier for socket in modifier.node_group.interface.items_tree
                      if socket.item_type == 'SOCKET' and socket.in_out == 'INPUT' and socket.name == label)
    return getattr(modifier.properties.inputs, identifier)


def is_surface(modifier):
    return modifier is not None and modifier.type == 'NODES' and modifier.node_group is not None and bool(
        modifier.node_group.get("snow_shaker_surface"))
