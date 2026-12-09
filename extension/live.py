# SPDX-License-Identifier: GPL-3.0-or-later

"""Local snow deposits and the shared Nebula worker."""

import ctypes
import os
from collections import defaultdict, deque
from math import ceil, cos, floor, sin, sqrt, tau
from pathlib import Path
from random import Random
from struct import Struct, iter_unpack
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from mathutils import Vector
from mathutils.kdtree import KDTree

from . import snow

RUNTIME = Path(__file__).with_name("nebula_runtime")
MAX_DOMAIN = 4.6
RESOLUTION = 65
GRAIN = Struct("<4f")
FLOAT = Struct("<f")
HEADER = Struct("<I")
CONFIG = Struct("<II5f")
COMMAND = Struct("<II3f")
STEP, PUSH, SETTLE, EMIT, PARK = range(5)
FINAL = 1 << 31
SNOWFALL_CAPACITY = 8192
MAX_EMISSION = 192
SHOVEL_WIDTH_FRACTION = 0.87


def available():
    return sys.platform == 'win32' and (RUNTIME / "snow_shaker_nebula.exe").is_file()


class Worker:
    def __init__(self, patch):
        import _winapi
        import msvcrt
        from ctypes import wintypes

        self.temp = TemporaryDirectory(prefix="snow-shaker-")
        self.process = None
        self.log = None
        self.output = None
        self.peek = ctypes.windll.kernel32.PeekNamedPipe
        self.peek.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD,
                              wintypes.LPDWORD, wintypes.LPDWORD]
        self.peek.restype = wintypes.BOOL
        self.available_bytes = wintypes.DWORD()
        self.snowfall = patch.snowfall
        self.count = len(patch.particles)
        self.capacity = SNOWFALL_CAPACITY if self.snowfall else self.count
        self.pending = False
        self.max_frame_size = HEADER.size + self.capacity * GRAIN.size
        self.buffer = bytearray()
        folder = Path(self.temp.name)
        config = folder / "start.bin"
        try:
            with config.open('wb') as stream:
                stream.write(CONFIG.pack(self.count, self.snowfall, patch.domain, *patch.blade_size, *patch.start))
                stream.write(patch.terrain)
                stream.write(b''.join(GRAIN.pack(*p) for p in patch.particles))
            self.log_path = folder / "nebula.log"
            self.log = self.log_path.open('wb')
            read_handle, write_handle = _winapi.CreatePipe(None, self.max_frame_size)
            self.output = os.fdopen(msvcrt.open_osfhandle(read_handle, os.O_RDONLY | os.O_BINARY), 'rb', buffering=0)
            with os.fdopen(msvcrt.open_osfhandle(write_handle, os.O_WRONLY | os.O_BINARY), 'wb', buffering=0) as writer:
                self.process = subprocess.Popen(
                    [str(RUNTIME / "snow_shaker_nebula.exe"), str(config)], cwd=RUNTIME,
                    stdin=subprocess.PIPE, stdout=writer, stderr=self.log, bufsize=0,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            self.pipe = read_handle
            self.send(STEP, patch.start)
        except (OSError, snow.ShakerError) as error:
            self.close()
            raise snow.ShakerError(f"Could not start Nebula ({error})") from error

    def send(self, command, target=(0.0, 0.0), particles=(), *, blade_width=0.0):
        try:
            message = COMMAND.pack(command, len(particles), *target, blade_width)
            if particles:
                message += b''.join(GRAIN.pack(*particle) for particle in particles)
            self.process.stdin.write(message)
        except OSError as error:
            raise self.failure() from error
        self.sent = monotonic()
        self.pending = True

    def failure(self):
        try:
            log = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            log = []
        detail = log[-1] if log and log[-1].startswith("Nebula:") else "Vulkan worker stopped responding"
        return snow.ShakerError(detail)

    def poll(self):
        if not self.pending:
            return None
        if not self.peek(self.pipe, None, 0, None, ctypes.byref(self.available_bytes), None):
            raise self.failure()
        size = min(self.available_bytes.value, self.max_frame_size - len(self.buffer))
        if size:
            self.buffer.extend(self.output.read(size))
        if len(self.buffer) >= HEADER.size:
            info, = HEADER.unpack_from(self.buffer)
            count = info & ~FINAL
            if not self.count <= count <= self.capacity:
                raise snow.ShakerError("Nebula returned an invalid grain count")
            if len(self.buffer) == HEADER.size + count * GRAIN.size:
                positions = list(iter_unpack(GRAIN.format, memoryview(self.buffer)[HEADER.size:]))
                self.buffer.clear()
                self.count = count
                self.pending = False
                return bool(info & FINAL), positions
        if self.process.poll() is not None or monotonic() - self.sent > 8:
            raise self.failure()
        return None

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process = None
        if self.output is not None:
            self.output.close()
        if self.log is not None:
            self.log.close()
        self.temp.cleanup()


def connected_layer(hits, center, reach, cell, depth, seed, location):
    ix, iy = floor(location.x / cell), floor(location.y / cell)
    candidates = (((i, j), hit) for i in range(ix - 2, ix + 3)
                  for j in range(iy - 2, iy + 3) for hit in hits.get((i, j), ())
                  if hit.visible and hit.amount > 0)

    def distance(candidate):
        (i, j), hit = candidate
        top = hit.z + snow.base_depth(i, j, hit, cell, depth, seed) * hit.amount
        return ((i + 0.5) * cell - location.x)**2 + ((j + 0.5) * cell - location.y)**2 + (top - location.z)**2

    key, hit = min(candidates, key=distance, default=(None, None))
    if key is None:
        raise snow.ShakerError("Start Live Shovel over a patch of snow")
    layers = {key: hit}
    pending = deque([key])
    while pending:
        i, j = pending.popleft()
        hit = layers[i, j]
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            key = i + dx, j + dy
            if key in layers or max(abs(key[0] - center[0]), abs(key[1] - center[1])) > reach:
                continue
            expected = hit.z - cell * (dx * hit.nx + dy * hit.ny) / max(hit.nz, 0.2)
            neighbor = min(hits.get(key, ()), key=lambda other: abs(other.z - expected), default=None)
            if neighbor is not None and abs(neighbor.z - expected) <= cell * 0.72:
                layers[key] = neighbor
                pending.append(key)
    return layers


def lattice_weights(x, y, cell):
    a, b = x / cell - 0.5, y / cell - 0.5
    i, j = floor(a), floor(b)
    for u, wx in ((i, 1 - (a - i)), (i + 1, a - i)):
        for v, wy in ((j, 1 - (b - j)), (j + 1, b - j)):
            yield (u, v), wx * wy


def terrain_bytes(height, x0, y0, z0, domain, scale):
    step = domain / (RESOLUTION - 3) / scale
    return b''.join(FLOAT.pack((height(x0 + (i - 1) * step, y0 + (j - 1) * step) - z0) * scale)
                    for j in range(RESOLUTION) for i in range(RESOLUTION))


def fit_patch_center(focus, cursor, width, radius, cell):
    if focus is None:
        return cursor.copy()
    # Keep the first dab and its brush footprint inside the visible patch.
    margin = max(0.0, width * 0.5 - radius * 1.8 - cell * 0.25)
    x = min(cursor.x + margin, max(cursor.x - margin, focus.x))
    y = min(cursor.y + margin, max(cursor.y - margin, focus.y))
    z = min(cursor.z + radius, max(cursor.z - radius, focus.z))
    return Vector((x, y, z))


class Patch:
    snowfall = False

    def __init__(self, context, obj, cursor, radius, depth, *, center=None):
        state = obj[snow.PREVIEW]
        self.cell, self.depth, self.seed = state["cell"], depth, state["seed"]
        self.min_patch = state.get("min_patch", snow.DEFAULT_MIN_PATCH)
        self.coverage = state.get("coverage", 1.0)
        self.hits = snow.load_hits(state)
        self.matrix = obj.matrix_world.copy()
        self.inverse = self.matrix.inverted_safe()
        self.radius = min(9 * self.cell, max(self.cell * 0.76, radius))
        self.reach = min(25, max(10, ceil(self.radius * 3.3 / self.cell) + 1))
        cell = self.cell
        width = (self.reach * 2 + 3) * cell
        self.center = fit_patch_center(center, cursor, width, self.radius, cell)
        i, j = self.cell_index = floor(self.center.x / cell), floor(self.center.y / cell)
        self.x0, self.y0 = self.center.x - width * 0.5, self.center.y - width * 0.5
        self.domain = min(MAX_DOMAIN, width * 0.092 / cell)
        self.scale = self.domain / width
        self.layers = connected_layer(self.hits, self.cell_index, self.reach, cell, depth, self.seed, cursor)
        self.seeds = [(key, hit) for key, hit in self.layers.items() if hit.visible and hit.amount > 0]
        self.support = dict(self.layers)
        locations = list(self.layers.items())
        tree = KDTree(len(locations))
        for index, ((a, b), _) in enumerate(locations):
            tree.insert((a, b, 0), index)
        tree.balance()
        scene, depsgraph = context.scene, context.evaluated_depsgraph_get()
        down = self.matrix.to_3x3() @ snow.DOWN
        stretch = down.length
        down.normalize()
        self.heights = {}
        for b in range(j - self.reach - 3, j + self.reach + 5):
            for a in range(i - self.reach - 3, i + self.reach + 5):
                key = a, b
                hit = self.layers.get(key)
                height = hit.z if hit else None
                if hit is None:
                    _, index, _ = tree.find((a, b, 0))
                    (u, v), near = locations[index]
                    offset = -cell * ((a - u) * near.nx + (b - v) * near.ny) / max(near.nz, 0.2)
                    expected = near.z + min(cell, max(-cell, offset))
                    top = expected + cell * 0.75
                    low = min(expected - self.radius * 1.4, expected - cell * 1.2)
                    for _ in range(6):
                        if top <= low:
                            break
                        origin = self.matrix @ Vector(((a + 0.5) * cell, (b + 0.5) * cell, top))
                        found, point, normal, _, target, _ = scene.ray_cast(depsgraph, origin, down,
                                                                         distance=(top - low) * stretch)
                        if not found:
                            break
                        z = (self.inverse @ point).z
                        normal = (self.matrix.to_3x3().transposed() @ normal).normalized()
                        if not target.get(snow.SNOW_TAG) and normal.z > 0.26:
                            self.support[key] = snow.Hit(z, *normal, 0.0, False)
                            height = z
                            break
                        top = z - cell * 0.002
                    if height is None:
                        height = low
                self.heights[key] = height

        self.z0 = min(self.heights.values()) - 0.18 / self.scale
        if (max(self.heights.values()) - self.z0) * self.scale > self.domain - 0.35:
            raise snow.ShakerError("This slope is too tall for one Live Shovel stroke. Try a flatter area")
        self.terrain = terrain_bytes(self.height, self.x0, self.y0, self.z0, self.domain, self.scale)
        self.start = self.target(cursor)
        self.blade_size = (self.radius * self.scale * SHOVEL_WIDTH_FRACTION,
                           min(0.7, max(0.10, depth * self.scale * 1.8)))
        self.particles = []
        spacing = cell * self.scale
        for (a, b), hit in self.seeds:
            thickness = snow.base_depth(a, b, hit, cell, depth, self.seed) * hit.amount * self.scale
            levels = min(3, max(1, ceil(thickness / 0.05)))
            volume = spacing**2 * thickness / (levels * 4)
            for dx, dy in ((0.25, 0.25), (0.25, 0.75), (0.75, 0.25), (0.75, 0.75)):
                for level in range(levels):
                    x = (a + dx) * cell
                    y = (b + dy) * cell
                    z = self.height(x, y)
                    self.particles.append(((x - self.x0) * self.scale,
                                           (z - self.z0) * self.scale + max(0.012, thickness * (level + 0.5) / levels),
                                           (y - self.y0) * self.scale, volume))

    def height(self, x, y):
        return sum(self.heights[key] * weight for key, weight in lattice_weights(x, y, self.cell))

    def target(self, position):
        pad = self.radius * self.scale
        return tuple(max(pad, min(self.domain - pad, (value - origin) * self.scale))
                     for value, origin in ((position.x, self.x0), (position.y, self.y0)))

    def contains(self, position):
        x, y = self.target(position)
        return (abs((position.x - self.x0) * self.scale - x) < 0.001
                and abs((position.y - self.y0) * self.scale - y) < 0.001)

    def cut(self):
        for _, hit in self.seeds:
            hit.amount = 0.0

    def deposit(self, particles):
        self.cut()
        volumes = defaultdict(float)
        i, j = self.cell_index
        valid = {key: hit for key, hit in self.support.items()
                 if max(abs(key[0] - i), abs(key[1] - j)) <= self.reach
                 and (key not in self.layers or hit.visible or hit.amount <= 0.0)}
        for x, y, z, volume in particles:
            weights = {key: weight for key, weight in lattice_weights(
                self.x0 + x / self.scale, self.y0 + z / self.scale, self.cell) if key in valid}
            total = sum(weights.values())
            if total > 0:
                for key, weight in weights.items():
                    volumes[key] += volume * weight / total

        scale = self.scale**3 * self.cell**2
        placed = {}
        for (a, b), volume in volumes.items():
            thickness = volume / scale
            if thickness < min(self.depth * 0.12, self.cell * 0.14):
                continue
            hit = valid[a, b]
            if (a, b) not in self.layers:
                column = self.hits.setdefault((a, b), [])
                nearby = min(column, key=lambda other: abs(other.z - hit.z), default=None)
                if nearby is not None and abs(nearby.z - hit.z) <= self.cell * 0.30:
                    hit = nearby
                else:
                    column.append(hit)
            hit.amount += thickness / snow.base_depth(a, b, hit, self.cell, self.depth, self.seed)
            placed[a, b] = [hit]
        return placed


class SnowfallPatch:
    snowfall = True
    blade_size = 0.0, 0.0
    start = 0.0, 0.0

    def __init__(self, tree, frame, cursor, radius, cell, depth, slope, existing, *, center=None):
        self.inverse = frame.inverted()
        local_cursor = self.inverse @ cursor
        focus = self.inverse @ center if center is not None else None
        self.cell, self.depth = cell, depth
        self.seed = existing["seed"] if existing is not None else 1
        self.radius = min(14 * cell, max(2.2 * cell, radius))
        self.random = Random(self.seed)
        reach = ceil(2.55 * self.radius / cell) + 2
        width = (reach * 2 + 3) * cell
        center = self.center = fit_patch_center(focus, local_cursor, width, self.radius, cell)
        i, j = floor(center.x / cell), floor(center.y / cell)
        self.x0, self.y0 = center.x - width * 0.5, center.y - width * 0.5
        self.domain = min(MAX_DOMAIN, width * 0.12 / cell)
        self.scale = self.domain / width

        old = snow.load_hits(existing) if existing is not None else {}
        self.support = {}
        self.heights = {}
        minimum_normal = cos(slope)
        top = center.z + self.radius * 2.35
        low = center.z - self.radius * 2.25
        world_depth = (top - low) * frame.col[2].length
        normal_transform = frame.to_3x3().transposed()
        for b in range(j - reach - 3, j + reach + 5):
            for a in range(i - reach - 3, i + reach + 5):
                origin = frame @ Vector(((a + 0.5) * cell, (b + 0.5) * cell, top))
                location, normal, _, _ = tree.ray_cast(origin, snow.DOWN, world_depth)
                if location is None or normal.z <= 0.0:
                    continue
                z = (self.inverse @ location).z
                self.heights[a, b] = z
                if normal.z < minimum_normal:
                    continue
                nz = (normal_transform @ normal).normalized()
                self.support[a, b] = snow.Hit(z, *nz, 0.0)
                for hit in old.get((a, b), ()):
                    if hit.visible and abs(hit.z - z) <= cell * 0.45:
                        self.heights[a, b] += snow.base_depth(a, b, hit, cell, depth, self.seed) * hit.amount
                        break
        if not self.support:
            raise snow.ShakerError("Aim Live Snowfall at an exposed, upward-facing surface")
        # Empty columns catch no mesh, even if a grain reaches the solver's floor.
        self.void_height = min(self.heights.values()) - cell * 0.35
        self.z0 = self.void_height - 0.17 / self.scale
        self.terrain = terrain_bytes(self.height, self.x0, self.y0, self.z0, self.domain, self.scale)
        self.volume = cell**2 * depth * 0.35 * self.scale**3
        self.particles = self.emit(cursor, min(144, max(60, ceil(2.4 * (self.radius / cell)**2))))

    def height(self, x, y):
        return sum(self.heights.get(key, self.void_height) * weight
                   for key, weight in lattice_weights(x, y, self.cell))

    def contains(self, center):
        pad = self.radius * self.scale
        cx, cz = (center.x - self.x0) * self.scale, (center.y - self.y0) * self.scale
        return pad <= cx <= self.domain - pad and pad <= cz <= self.domain - pad

    def emit(self, cursor, count):
        if cursor is None or count <= 0:
            return []
        center = self.inverse @ cursor
        if not self.contains(center):
            return []
        particles = []
        rng = self.random
        for _ in range(min(count, MAX_EMISSION)):
            angle = rng.uniform(0, tau)
            distance = self.radius * sqrt(rng.random())
            x, y = center.x + cos(angle) * distance, center.y + sin(angle) * distance
            ground = self.height(x, y)
            high = max(center.z + self.radius * 0.83, ground + self.radius * 0.43)
            height = (high - self.z0 + self.radius * rng.uniform(0.0, 0.35)) * self.scale
            height = min(self.domain - 0.15, height)
            if height > (ground - self.z0) * self.scale + 0.065:
                particles.append(((x - self.x0) * self.scale, height, (y - self.y0) * self.scale, self.volume))
        return particles

    def deposits(self, particles):
        volumes = defaultdict(float)
        max_height = max(self.depth * 3.5, self.radius * 0.75, self.cell * 2)
        for x, height, y, volume in particles:
            world_z = self.z0 + height / self.scale
            xy = self.x0 + x / self.scale, self.y0 + y / self.scale
            for key, share in lattice_weights(*xy, self.cell):
                if key not in self.support:
                    continue
                above = world_z - self.heights[key]
                if -self.cell * 0.65 <= above <= max_height:
                    volumes[key] += volume * share
        additions = {}
        area = self.scale**3 * self.cell**2
        for (i, j), volume in volumes.items():
            thickness = volume / area
            if thickness < min(self.depth * 0.12, self.cell * 0.10):
                continue
            hit = self.support[i, j]
            hit.amount = thickness / snow.base_depth(i, j, hit, self.cell, self.depth, self.seed)
            additions[i, j] = [hit]
        return additions
