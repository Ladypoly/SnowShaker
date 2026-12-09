# SPDX-License-Identifier: GPL-3.0-or-later

"""Layered surface sampling and closed snow meshes."""

from dataclasses import dataclass
from math import cos, floor, pi, sin, sqrt
from random import Random

from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree
from mathutils.noise import noise

SNOW_TAG = "snow_shaker"
PREVIEW = "snow_shaker_preview"
SMOOTH = "Snow Shaker Surface"
MAX_COLUMNS = 100_000
MAX_HITS = 85_000
DEFAULT_MIN_PATCH = 3
DOWN = Vector((0, 0, -1))
MESH_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META', 'CURVES'}


class ShakerError(Exception):
    pass


@dataclass(slots=True)
class Hit:
    z: float
    nx: float
    ny: float
    nz: float
    amount: float = 1.0
    visible: bool = True


def scene_geometry(context, selected_only):
    """Snapshot evaluated, visible geometry, including visible instances."""
    vertices, triangles, bounds = [], [], []
    cache = {}
    selected = set(context.selected_objects) if selected_only else None
    depsgraph = context.evaluated_depsgraph_get()
    viewport = context.space_data if context.area and context.area.type == 'VIEW_3D' else None
    for instance in depsgraph.object_instances:
        obj = instance.object
        owner = instance.parent.original if instance.is_instance else obj.original
        if (obj.type not in MESH_TYPES or owner.get(SNOW_TAG) or obj.original.get(SNOW_TAG)
                or not instance.show_self
                or (selected is not None and owner not in selected)):
            continue
        if not owner.visible_get(view_layer=context.view_layer, viewport=viewport):
            continue

        key = obj.as_pointer()
        if key not in cache:
            mesh = obj.data if obj.type == 'MESH' else obj.to_mesh()
            try:
                if mesh is None or not mesh.polygons:
                    cache[key] = None
                else:
                    mesh.calc_loop_triangles()
                    cache[key] = ([v.co.copy() for v in mesh.vertices],
                                  [tuple(tri.vertices) for tri in mesh.loop_triangles])
            finally:
                if obj.type != 'MESH':
                    obj.to_mesh_clear()
        geometry = cache[key]
        if geometry is None:
            continue
        coordinates, indices = geometry
        matrix = instance.matrix_world
        world = [matrix @ co for co in coordinates]
        base = len(vertices)
        vertices.extend(world)
        mirrored = matrix.is_negative
        triangles.extend((base + a, base + c, base + b) if mirrored else
                         (base + a, base + b, base + c) for a, b, c in indices)
        bounds.append((min(v.x for v in world), max(v.x for v in world),
                       min(v.y for v in world), max(v.y for v in world),
                       min(v.z for v in world), max(v.z for v in world)))

    if not triangles:
        raise ShakerError("No visible surfaces in the chosen scope")
    return BVHTree.FromPolygons(vertices, triangles, all_triangles=True), bounds


def scene_columns(bounds, cell):
    columns = set()
    for x_min, x_max, y_min, y_max, _, _ in bounds:
        left, right = floor(x_min / cell), floor(x_max / cell) + 1
        bottom, top = floor(y_min / cell), floor(y_max / cell) + 1
        if (right - left) * (top - bottom) > MAX_COLUMNS:
            raise ShakerError("Scene is too wide at this grain size. Increase Grain Size or use Brush Snow")
        for i in range(left, right):
            columns.update((i, j) for j in range(bottom, top))
            if len(columns) > MAX_COLUMNS:
                raise ShakerError("Too many snow samples. Increase Grain Size or use Brush Snow")
    return columns


def scene_cell_size(bounds):
    widths = [(x1 - x0, y1 - y0) for x0, x1, y0, y1, _, _ in bounds]
    widths_xy = sorted(max(x, y) for x, y in widths if min(x, y) > 0)
    typical = widths_xy[len(widths_xy) // 2] if widths_xy else 1.0
    return max(0.0001, typical * 0.035, sqrt(sum(x * y for x, y in widths) / 26_000))


def disk_columns(center, radius, cell):
    for i in range(floor((center.x - radius) / cell), floor((center.x + radius) / cell) + 1):
        x = (i + 0.5) * cell
        for j in range(floor((center.y - radius) / cell), floor((center.y + radius) / cell) + 1):
            if (x - center.x) ** 2 + ((j + 0.5) * cell - center.y) ** 2 <= radius ** 2:
                yield i, j


def brush_columns(stamps, radius, cell):
    columns = set()
    for center in stamps:
        columns.update(disk_columns(center, radius, cell))
        if len(columns) > MAX_COLUMNS:
            raise ShakerError("Brush area is too large at this grain size. Increase Grain Size or paint a smaller area")
    return columns


def sample_snow(tree, bounds, columns, cell, coverage, slope, reach, seed):
    hits = {}
    if coverage <= 0:
        return hits
    phase = Random(seed).uniform(-500, 500)
    epsilon = max(cell * 0.002, 0.00001)
    top = max(box[5] for box in bounds) + cell
    bottom = min(box[4] for box in bounds) - cell
    minimum_normal = cos(slope)
    directions = [
        Vector((sin(reach) * cos(a * pi / 3), sin(reach) * sin(a * pi / 3), cos(reach)))
        for a in range(6)
    ] if reach else []
    count = 0
    for i, j in sorted(columns):
        x, y = (i + 0.5) * cell, (j + 0.5) * cell
        origin = Vector((x, y, top))
        layers = []
        # A lower layer can collect snow when it has an open path to the sky at a slant.
        for cast in range(32):
            location, normal, _, _ = tree.ray_cast(origin, DOWN, max(0.0, origin.z - bottom))
            if location is None:
                break
            origin.z = location.z - epsilon
            if normal.z < minimum_normal:
                continue
            if layers and layers[-1].z - location.z < cell * 0.4:
                continue
            if coverage < 1:
                pattern = noise(Vector((i * 0.19 + phase, j * 0.19, location.z / cell * 0.13)))
                fine = noise(Vector((i * 1.7, j * 1.7 + phase, location.z / cell)))
                if 0.5 + 0.42 * pattern + 0.05 * fine > coverage:
                    continue
            if cast and not any(
                tree.ray_cast(location + normal * (epsilon * 3), direction)[0] is None
                for direction in directions if normal.dot(direction) > 0.06
            ):
                continue
            layers.append(Hit(location.z, normal.x, normal.y, normal.z))
            count += 1
            if count > MAX_HITS:
                raise ShakerError("Too many snow layers. Increase Grain Size or shake a smaller area")
            if len(layers) == 8:
                break
        if layers:
            hits[i, j] = layers
    return hits


def base_depth(i, j, hit, cell, depth, seed):
    phase = (seed % 4093) * 0.087
    pattern = noise(Vector((i * 0.23 + phase, j * 0.23, hit.z / cell * 0.16)))
    return depth * (0.90 + 0.42 * pattern) * (0.65 + 0.35 * hit.nz)


def snow_mesh(hits, cell, depth, seed, min_patch=DEFAULT_MIN_PATCH, coverage=1.0):
    """Build watertight patches and record which deposits contribute to the surface."""
    deposits = []
    phase = Random(seed).uniform(-500, 500)
    for (i, j), layers in hits.items():
        for hit in layers:
            hit.visible = False
            if hit.amount <= 0 or coverage <= 0:
                continue
            if coverage < 1:
                pattern = noise(Vector((i * 0.19 + phase, j * 0.19, hit.z / cell * 0.13)))
                if 0.5 + 0.48 * pattern > coverage:
                    continue
            deposits.append((i, j, hit))
    cells = {}
    for index, (i, j, _) in enumerate(deposits):
        cells.setdefault((i, j), []).append(index)

    parents = list(range(4 * len(deposits)))
    corner_mask = [1, 2, 4, 8] * len(deposits)
    patches = list(range(len(deposits)))
    patch_sizes = [1] * len(deposits)

    def root(links, index):
        while links[index] != index:
            links[index] = links[links[index]]
            index = links[index]
        return index

    for (i, j), left in cells.items():
        for axis, neighbor, corners in (
            (0, (i + 1, j), ((1, 0), (2, 3))),
            (1, (i, j + 1), ((3, 0), (2, 1))),
        ):
            matches = []
            for a in left:
                first = deposits[a][2]
                for b in cells.get(neighbor, ()):
                    second = deposits[b][2]
                    gradient_a = (first.nx, first.ny)[axis] / first.nz
                    gradient_b = (second.nx, second.ny)[axis] / second.nz
                    predicted = -0.5 * (gradient_a + gradient_b) * cell
                    change = second.z - first.z
                    error = abs(change - predicted)
                    if error <= 0.70 * cell and abs(change) <= max(0.85 * cell, abs(predicted) + 0.45 * cell):
                        matches.append((error + 0.2 * abs(change), a, b))
            used_left, used_right = set(), set()
            for _, a, b in sorted(matches):
                if a in used_left or b in used_right:
                    continue
                pairs = [(root(parents, 4 * a + u), root(parents, 4 * b + v)) for u, v in corners]
                # Prevent two layers from the same cell sharing a corner through a neighbor.
                if any(u != v and corner_mask[u] & corner_mask[v] for u, v in pairs):
                    continue
                for u, v in pairs:
                    if u != v:
                        parents[v] = u
                        corner_mask[u] |= corner_mask[v]
                left_patch, right_patch = root(patches, a), root(patches, b)
                if left_patch != right_patch:
                    if patch_sizes[left_patch] < patch_sizes[right_patch]:
                        left_patch, right_patch = right_patch, left_patch
                    patches[right_patch] = left_patch
                    patch_sizes[left_patch] += patch_sizes[right_patch]
                used_left.add(a)
                used_right.add(b)

    positions, top_faces, borders = {}, [], {}
    for index, (i, j, hit) in enumerate(deposits):
        if patch_sizes[root(patches, index)] < min_patch:
            continue
        hit.visible = True
        thickness = base_depth(i, j, hit, cell, depth, seed) * hit.amount
        face = []
        for k, (dx, dy) in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
            key = root(parents, 4 * index + k)
            if key not in positions:
                x, y = i + dx, j + dy
                jx = 0.17 * noise(Vector((x * 0.78, y * 0.78, 13.41)))
                jy = 0.17 * noise(Vector((x * 0.78, y * 0.78, 61.07)))
                positions[key] = [len(positions), (x + jx) * cell, (y + jy) * cell, 0.0, 0.0, 0]
            row = positions[key]
            x, y = row[1] - (i + 0.5) * cell, row[2] - (j + 0.5) * cell
            projected = -(hit.nx * x + hit.ny * y) / hit.nz
            row[3] += hit.z + min(cell * 0.8, max(-cell * 0.8, projected))
            row[4] += thickness
            row[5] += 1
            face.append(row[0])
        top_faces.append(tuple(face))
        for a, b in zip(face, face[1:] + face[:1]):
            if (b, a) in borders:
                del borders[b, a]
            else:
                borders[a, b] = None

    rim = {index for edge in borders for index in edge}
    sink = min(cell * 0.45, depth * 0.32)
    top, bottom, support = [], [], []
    for index, x, y, z, thickness, count in positions.values():
        z /= count
        thickness /= count
        taper = 0.61 if thickness <= depth else 0.78
        top.append((x, y, z + thickness * (taper if index in rim else 1.0)))
        bottom.append((x, y, z - sink))
        support.append(z)

    n = len(top)
    bottom_faces = [tuple(n + v for v in reversed(face)) for face in top_faces]
    walls = [(b, a, a + n, b + n) for a, b in borders]
    return top + bottom, top_faces + bottom_faces + walls, support + support


def store_hits(hits, cell, depth, seed, min_patch, coverage=1.0):
    values, hidden = [], []
    for (i, j), layers in hits.items():
        for hit in layers:
            if hit.amount > 0 and not hit.visible:
                hidden.append(len(values) // 7)
            values.extend((float(i), float(j), hit.z, hit.nx, hit.ny, hit.nz, hit.amount))
    return {"cell": cell, "depth": depth, "seed": seed, "min_patch": min_patch,
            "coverage": coverage, "hits": values, "hidden": hidden}


def load_hits(state):
    hits = {}
    hidden = set(state.get("hidden", ()))
    rows = zip(*[iter(state["hits"])] * 7, strict=True)
    for index, (i, j, z, nx, ny, nz, amount) in enumerate(rows):
        hits.setdefault((int(i), int(j)), []).append(Hit(z, nx, ny, nz, amount, index not in hidden))
    return hits


def merge_hits(original, additions, cell):
    """Accumulate a new stroke on the preview's existing lattice."""
    count = sum(map(len, original.values()))
    changed = False
    for key, new_layers in additions.items():
        layers = original.setdefault(key, [])
        for incoming in new_layers:
            nearest = min(layers, key=lambda hit: abs(hit.z - incoming.z), default=None)
            if nearest is not None and abs(nearest.z - incoming.z) <= 0.45 * cell:
                amount = min(3.2, nearest.amount + incoming.amount)
                changed |= amount > nearest.amount
                nearest.amount = amount
            elif len(layers) < 8:
                if count >= MAX_HITS:
                    raise ShakerError("This snow preview is full. Deselect it to start a new one")
                layers.append(incoming)
                changed = True
                count += 1
    return changed


def shovel_snow(hits, stamps, radius, cell, depth, seed):
    active = [(i, j, hit) for (i, j), layers in hits.items() for hit in layers if hit.amount > 0]
    cells = {}
    for index, (i, j, hit) in enumerate(active):
        surface = hit.z + base_depth(i, j, hit, cell, depth, seed) * hit.amount * 0.72
        cells.setdefault((i, j), []).append((index, surface))
    removed = set()
    for center in stamps:
        for key in disk_columns(center, radius, cell):
            layers = cells.get(key)
            if not layers:
                continue
            index, surface = min(layers, key=lambda layer: abs(layer[1] - center.z))
            if abs(surface - center.z) <= max(depth * 0.75, radius * 0.55) + cell * 0.5:
                removed.add(index)

    if not removed:
        return 0

    remaining = [(index, i, j, hit) for index, (i, j, hit) in enumerate(active)
                 if index not in removed and hit.visible]
    banks = KDTree(len(remaining))
    for index, i, j, hit in remaining:
        banks.insert(((i + 0.5) * cell, (j + 0.5) * cell, hit.z * 2.0), index)
    banks.balance()
    for index in sorted(removed):
        i, j, hit = active[index]
        if remaining and hit.visible:
            nearby = banks.find_n(((i + 0.5) * cell, (j + 0.5) * cell, hit.z * 2.0), 8)
            volume = base_depth(i, j, hit, cell, depth, seed) * hit.amount
            for _, other, distance in nearby:
                a, b, bank = active[other]
                if (distance > max(radius * 0.95, cell * 1.5)
                        or abs(bank.z - hit.z) > max(cell * 0.75, radius * 0.36)
                        or bank.amount >= 3.2):
                    continue
                scale = base_depth(a, b, bank, cell, depth, seed)
                transferred = min(volume, (3.2 - bank.amount) * scale)
                bank.amount += transferred / scale
                volume -= transferred
                if volume <= 1e-8:
                    break
        hit.amount = 0.0
    return len(removed)
