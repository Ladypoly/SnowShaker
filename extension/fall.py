# SPDX-License-Identifier: GPL-3.0-or-later

"""Fall, flutter, and accumulate flakes against a static evaluated scene."""

from dataclasses import dataclass
from math import cos, floor, pi, sin, sqrt
from random import Random

from mathutils import Vector

from .snow import Hit, MAX_HITS


@dataclass(slots=True)
class Flake:
    position: Vector
    phase: float
    terminal_speed: float
    vertical_speed: float
    age: float = 0.0


class Snowfall:
    def __init__(self, tree, cell, radius, height, coverage, slope, seed, landing_frame=None):
        self.tree = tree
        self.cell = cell
        self.radius = radius
        self.height = height
        self.coverage = coverage
        self.min_normal = cos(slope)
        self.random = Random(seed)
        self.flakes = []
        self.hits = {}
        self.hit_count = 0
        self.revision = 0
        self.world_to_landing = landing_frame.inverted() if landing_frame is not None else None
        self.normal_to_landing = landing_frame.to_3x3().transposed() if landing_frame is not None else None
        self.drift = min(radius * 0.6, 0.42)
        self.lifetime = 2.0 + 1.05 * sqrt(height)

    def emit(self, center, count):
        for _ in range(min(count, 2400 - len(self.flakes))):
            angle = self.random.uniform(0, 2 * pi)
            distance = self.radius * sqrt(self.random.random())
            position = center + Vector((cos(angle) * distance, sin(angle) * distance,
                                        self.height * self.random.uniform(0.84, 1.16)))
            speed = sqrt(self.height) * self.random.uniform(1.7, 2.8)
            self.flakes.append(Flake(position, self.random.uniform(0, 2 * pi), speed, -0.3 * speed))

    def step(self, dt):
        falling = []
        for flake in self.flakes:
            flake.age += dt
            if flake.age > self.lifetime:
                continue
            flake.vertical_speed = max(-flake.terminal_speed, flake.vertical_speed - 9.81 * dt)
            flutter = flake.phase + 5.2 * flake.age
            travel = Vector((self.drift * (0.45 * cos(flake.phase) + sin(flutter)),
                             self.drift * (0.45 * sin(flake.phase) + cos(flutter)),
                             flake.vertical_speed)) * dt
            contact, normal, _, _ = self.tree.ray_cast(flake.position, travel, travel.length)
            if contact is not None:
                if normal.z >= self.min_normal and self.random.random() < self.coverage:
                    self.deposit(contact, normal)
                continue
            flake.position += travel
            falling.append(flake)
        self.flakes = falling

    def settle(self):
        while self.flakes:
            self.step(1 / 30)

    def deposit(self, contact, normal):
        if self.world_to_landing is not None:
            contact = self.world_to_landing @ contact
            normal = (self.normal_to_landing @ normal).normalized()
            if normal.z <= 1e-6:
                return
        cell = self.cell
        i, j = floor(contact.x / cell), floor(contact.y / cell)
        dx, dy = (i + 0.5) * cell - contact.x, (j + 0.5) * cell - contact.y
        offset = -(normal.x * dx + normal.y * dy) / normal.z
        z = contact.z + max(-0.75 * cell, min(0.75 * cell, offset))
        layers = self.hits.get((i, j), ())
        for hit in layers:
            if abs(hit.z - z) <= 0.45 * cell:
                if hit.amount < 3.2:
                    hit.amount = min(3.2, hit.amount + 0.20)
                    self.revision += 1
                return
        if self.hit_count < MAX_HITS and len(layers) < 8:
            self.hits.setdefault((i, j), []).append(Hit(z, normal.x, normal.y, normal.z, 0.63))
            self.hit_count += 1
            self.revision += 1
