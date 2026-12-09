# SPDX-License-Identifier: GPL-3.0-or-later

"""Depth-tested viewport sprites, using one instanced quad and one texel per particle."""

from functools import lru_cache

import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

FALLING, SETTLED, GRAINS, PUFFS = range(4)


@lru_cache(maxsize=1)
def program():
    varying = gpu.types.GPUStageInterfaceInfo("snow_sprite")
    varying.smooth('VEC2', "uv")
    varying.flat('FLOAT', "variation")
    varying.flat('FLOAT', "life")
    info = gpu.types.GPUShaderCreateInfo()
    info.vertex_in(0, 'VEC2', "corner")
    info.vertex_out(varying)
    info.fragment_out(0, 'VEC4', "fragColor")
    info.sampler(0, 'FLOAT_2D', "samples")
    info.push_constant('MAT4', "viewProjection")
    info.push_constant('VEC2', "viewport")
    info.push_constant('FLOAT', "projectedSize")
    info.push_constant('INT', "style")
    info.push_constant('INT', "grainCore")
    info.vertex_source("""
        void main() {
            int index = gpu_InstanceIndex;
            ivec2 texel = ivec2(index % 256, index / 256);
            vec4 sampleData = texelFetch(samples, texel, 0);
            vec4 center = viewProjection * vec4(sampleData.xyz, 1.0);
            float seed = fract(float(index) * 0.618034);
            variation = style == 0 ? sampleData.w : seed;
            life = style == 3 ? sampleData.w : 1.0;
            float pixels = projectedSize / max(center.w, 0.001);
            float minimum = style == 2 ? 4.5 : 3.2;
            float maximum = style == 2 ? 18.0 : 13.0;
            float radius = clamp(pixels, minimum, maximum) * mix(0.78, 1.34, variation);
            if (style == 1) radius *= mix(0.83, 1.23, sampleData.w);
            if (style == 3) radius *= mix(1.4, 0.7, life);
            vec2 offset = corner * radius;
            if (style == 2) {
                float jitter = fract(float(index) * 0.754878);
                offset += (vec2(seed, jitter) - 0.5) * radius * 0.45;
            }
            uv = corner;
            gl_Position = center;
            gl_Position.xy += offset * (2.0 / viewport) * center.w;
        }
    """)
    info.fragment_source("""
        void main() {
            vec2 p = uv;
            if (style == 1) p.y *= 1.22;
            if (style == 2) p.y *= 1.07;
            float r = length(p);
            float angle = atan(p.y, p.x) + 6.283185 * variation;
            float outline = style == 0
                ? 0.82 + 0.11 * cos(6.0 * angle) + 0.04 * sin(3.0 * angle)
                : 0.88 + 0.055 * cos(3.0 * angle) + 0.035 * sin(5.0 * angle);
            float edge = max(fwidth(r), style == 0 ? 0.15 : 0.09);
            float alpha = 1.0 - smoothstep(outline - edge, outline, r);
            if (alpha < 0.04) discard;
            if (style == 2) {
                if ((alpha >= 0.70) != (grainCore == 1)) discard;
                if (grainCore == 1) alpha = 1.0;
            }

            float dome = sqrt(max(0.0, 1.0 - r * r));
            float light = clamp(0.37 - 0.29 * p.x + 0.36 * p.y + 0.54 * dome, 0.0, 1.0);
            vec3 shade = mix(vec3(0.58, 0.70, 0.84), vec3(0.99, 0.995, 1.0), light);
            if (style == 0) {
                shade = mix(vec3(0.80, 0.90, 1.0), vec3(1.0), dome);
                alpha *= mix(0.62, 1.0, variation);
            }
            if (style == 1) alpha *= 0.84;
            if (style == 3) alpha *= 0.77 * life;
            fragColor = vec4(shade, alpha);
        }
    """)
    shader = gpu.shader.create_from_info(info)
    quad = batch_for_shader(shader, 'TRI_STRIP', {"corner": ((-1, -1), (1, -1), (-1, 1), (1, 1))})
    return shader, quad


def upload(points):
    count = len(points)
    if not count:
        return None
    rows = (count + 255) // 256
    data = np.zeros((rows * 256, 4), dtype=np.float32)
    data[:count] = points
    pixels = gpu.types.Buffer('FLOAT', data.size, data.ravel())
    return gpu.types.GPUTexture((256, rows), format='RGBA32F', data=pixels), count


def draw(region_view, *layers):
    if not any(sprites for sprites, _, _ in layers):
        return
    shader, quad = program()
    viewport = gpu.state.viewport_get()[2:]
    projection_scale = abs(gpu.matrix.get_projection_matrix()[1][1]) * viewport[1] * 0.5
    previous_blend = gpu.state.blend_get()
    previous_depth = gpu.state.depth_test_get()
    previous_mask = gpu.state.depth_mask_get()
    try:
        gpu.state.blend_set('ALPHA')
        gpu.state.depth_test_set('LESS_EQUAL')
        shader.bind()
        shader.uniform_float("viewProjection", region_view.perspective_matrix)
        shader.uniform_float("viewport", viewport)
        for sprites, style, radius in layers:
            if sprites is None:
                continue
            texture, count = sprites
            shader.uniform_sampler("samples", texture)
            shader.uniform_float("projectedSize", projection_scale * radius)
            shader.uniform_int("style", style)
            if style == GRAINS:
                # Depth-write the solid centers before blending the soft edges.
                gpu.state.depth_mask_set(True)
                shader.uniform_int("grainCore", 1)
                quad.draw_instanced(shader, instance_count=count)
            gpu.state.depth_mask_set(False)
            shader.uniform_int("grainCore", 0)
            quad.draw_instanced(shader, instance_count=count)
    finally:
        gpu.state.depth_mask_set(previous_mask)
        gpu.state.depth_test_set(previous_depth)
        gpu.state.blend_set(previous_blend)
