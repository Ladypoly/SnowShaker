# SPDX-License-Identifier: GPL-3.0-or-later

"""Local snow deposits and the Nebula worker used by Live Shovel."""

import ctypes
import os
from collections import defaultdict, deque
from math import ceil, floor
from pathlib import Path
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
CONFIG = Struct("<I5f")
COMMAND = Struct("<I2f")
FINAL = 1 << 31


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
        self.count = len(patch.particles)
        self.pending = False
        self.frame_size = HEADER.size + self.count * GRAIN.size
        self.buffer = bytearray()
        folder = Path(self.temp.name)
        config = folder / "start.bin"
        try:
            with config.open('wb') as stream:
                stream.write(CONFIG.pack(self.count, patch.domain, patch.blade_width, patch.blade_height, *patch.start))
                stream.write(patch.terrain)
                stream.write(b''.join(GRAIN.pack(*p) for p in patch.particles))
            self.log_path = folder / "nebula.log"
            self.log = self.log_path.open('wb')
            read_handle, write_handle = _winapi.CreatePipe(None, self.frame_size)
            self.output = os.fdopen(msvcrt.open_osfhandle(read_handle, os.O_RDONLY | os.O_BINARY), 'rb', buffering=0)
            with os.fdopen(msvcrt.open_osfhandle(write_handle, os.O_WRONLY | os.O_BINARY), 'wb', buffering=0) as writer:
                self.process = subprocess.Popen(
                    [str(RUNTIME / "snow_shaker_nebula.exe"), str(config)], cwd=RUNTIME,
                    stdin=subprocess.PIPE, stdout=writer, stderr=self.log, bufsize=0,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            self.pipe = read_handle
            self.send(0, patch.start)
        except (OSError, snow.ShakerError) as error:
            self.close()
            raise snow.ShakerError(f"Could not start Nebula ({error})") from error

    def send(self, command, target):
        try:
            self.process.stdin.write(COMMAND.pack(command, *target))
        except OSError as error:
            raise self.failure() from error
        self.sent = monotonic()
        self.pending = True

    def failure(self):
        try:
            log = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            log = []
        detail = log[-1] if log and log[-1].startswith("Live Shovel:") else "Vulkan worker stopped responding"
        return snow.ShakerError(detail)

    def poll(self):
        if not self.pending:
            return None
        if not self.peek(self.pipe, None, 0, None, ctypes.byref(self.available_bytes), None):
            raise self.failure()
        size = min(self.available_bytes.value, self.frame_size - len(self.buffer))
        if size:
            self.buffer.extend(self.output.read(size))
        if len(self.buffer) < self.frame_size:
            if self.process.poll() is not None or monotonic() - self.sent > 8:
                raise self.failure()
            return None
        info, = HEADER.unpack_from(self.buffer)
        if info & ~FINAL != self.count:
            raise snow.ShakerError("Nebula returned an invalid grain count")
        positions = list(iter_unpack(GRAIN.format, memoryview(self.buffer)[HEADER.size:]))
        self.buffer.clear()
        self.pending = False
        return bool(info & FINAL), positions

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
    candidates = (((i, j), hit) for i in range(center[0] - 2, center[0] + 3)
                  for j in range(center[1] - 2, center[1] + 3) for hit in hits.get((i, j), ())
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


class Patch:
    def __init__(self, context, obj, cursor, radius, depth):
        state = obj[snow.PREVIEW]
        self.cell, self.depth, self.seed = state["cell"], depth, state["seed"]
        self.min_patch = state.get("min_patch", snow.DEFAULT_MIN_PATCH)
        self.coverage = state.get("coverage", 1.0)
        self.hits = snow.load_hits(state)
        self.matrix = obj.matrix_world.copy()
        self.inverse = self.matrix.inverted_safe()
        self.cell_index = floor(cursor.x / self.cell), floor(cursor.y / self.cell)
        self.radius = min(9 * self.cell, max(self.cell * 0.76, radius))
        self.reach = ceil(self.radius * 2.65 / self.cell) + 1
        cell = self.cell
        i, j = self.cell_index
        self.x0, self.y0 = (i - self.reach - 1) * cell, (j - self.reach - 1) * cell
        width = (self.reach * 2 + 3) * cell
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
        grid_step = self.domain / (RESOLUTION - 3) / self.scale
        self.terrain = b''.join(FLOAT.pack(
            (self.height(self.x0 + (a - 1) * grid_step, self.y0 + (b - 1) * grid_step) - self.z0) * self.scale)
            for b in range(RESOLUTION) for a in range(RESOLUTION))
        self.start = self.target(cursor)
        self.blade_width = self.radius * self.scale * 0.76
        self.blade_height = min(0.7, max(0.10, depth * self.scale * 1.8))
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
        u, v = x / self.cell - 0.5, y / self.cell - 0.5
        i, j = floor(u), floor(v)
        tx, ty = u - i, v - j
        return sum(self.heights[i + a, j + b] * wx * wy
                   for a, wx in ((0, 1 - tx), (1, tx)) for b, wy in ((0, 1 - ty), (1, ty)))

    def target(self, position):
        pad = self.radius * self.scale
        return tuple(max(pad, min(self.domain - pad, (value - origin) * self.scale))
                     for value, origin in ((position.x, self.x0), (position.y, self.y0)))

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
            a = (self.x0 + x / self.scale) / self.cell - 0.5
            b = (self.y0 + z / self.scale) / self.cell - 0.5
            k, l = floor(a), floor(b)
            weights = {}
            for u, wx in ((k, 1 - (a - k)), (k + 1, a - k)):
                for v, wy in ((l, 1 - (b - l)), (l + 1, b - l)):
                    if (u, v) in valid:
                        weights[u, v] = wx * wy
            if not any(weights.values()):
                continue
            total = sum(weights.values())
            for key, weight in weights.items():
                volumes[key] += volume * weight / total

        scale = self.scale**3 * self.cell**2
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
