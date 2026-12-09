// SPDX-License-Identifier: GPL-3.0-or-later

#include "HeadlessCtx.h"
#include "MPMEngine.h"
#include "DefineShaderCompiler.h"
#include "ForceShaderCompiler.h"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <fcntl.h>
#include <io.h>

namespace {
constexpr uint32_t resolution = 65;
constexpr uint32_t snowfallCapacity = 8192;
constexpr uint32_t maxEmission = 192;
constexpr float dt = 1.0f / 60.0f;
constexpr uint32_t finished = 0x80000000u;
using Defines = std::vector<std::pair<std::string, std::string>>;

std::vector<uint32_t> loadShader(const std::string& name, const Defines& defines) {
    if (defines != Defines{{"P2G_WG", "128"}})
        throw std::runtime_error("Unexpected Nebula shader configuration");
    std::ifstream file("shaders/" + name + ".spv", std::ios::binary | std::ios::ate);
    auto size = file.tellg();
    if (size <= 0 || size % sizeof(uint32_t))
        throw std::runtime_error("Missing or invalid shader: " + name);
    std::vector<uint32_t> words(static_cast<size_t>(size) / sizeof(uint32_t));
    if (!file.seekg(0).read(reinterpret_cast<char*>(words.data()), size))
        throw std::runtime_error("Could not read shader: " + name);
    return words;
}

template<typename T>
void read(std::istream& source, T* data, size_t count = 1) {
    if (!source.read(reinterpret_cast<char*>(data), count * sizeof(T)))
        throw std::runtime_error("Incomplete simulation input");
}

struct Terrain {
    float step;
    std::vector<float> height = std::vector<float>(resolution * resolution);

    float at(float x, float z) const {
        float u = std::clamp(x / step + 1, 0.0f, float(resolution - 1));
        float v = std::clamp(z / step + 1, 0.0f, float(resolution - 1));
        auto i = std::min(uint32_t(u), resolution - 2);
        auto j = std::min(uint32_t(v), resolution - 2);
        auto row = [&](uint32_t k) {
            return std::lerp(height[k * resolution + i], height[k * resolution + i + 1], u - i);
        };
        return std::lerp(row(j), row(j + 1), v - j);
    }

    LocalMeshSDF sdf() const {
        LocalMeshSDF grid;
        grid.localMin = glm::vec3(-step);
        grid.cellSize = step;
        grid.res = resolution;
        grid.data.resize(resolution * resolution * resolution);
        for (uint32_t z = 0; z < resolution; ++z) {
            for (uint32_t y = 0; y < resolution; ++y) {
                for (uint32_t x = 0; x < resolution; ++x) {
                    grid.data[(z * resolution + y) * resolution + x] =
                        (float(y) - 1) * step - height[z * resolution + x];
                }
            }
        }
        return grid;
    }
};

struct Input {
    uint32_t snowfall;
    float domain;
    float bladeWidth;
    float bladeHeight;
    float startX, startZ;
};

enum Request : uint32_t { STEP, PUSH, SETTLE, EMIT, PARK };

struct Command {
    uint32_t type, grainCount;
    float x, z, bladeWidth;
};

void run(HeadlessCtx& ctx, std::istream& source) {
    static_assert(sizeof(glm::vec4) == 16 && sizeof(Input) == 24 && sizeof(Command) == 20);
    uint32_t count;
    read(source, &count);
    Input input;
    read(source, &input);
    const bool snowfall = input.snowfall == 1;
    const uint32_t capacity = snowfall ? snowfallCapacity : count;
    if (input.snowfall > 1 || count > capacity || count > 32768 || (!snowfall && !count))
        throw std::runtime_error("Invalid grain count");
    const float domain = input.domain;
    if (!std::isfinite(domain) || domain < 0.8f || domain > 4.601f)
        throw std::runtime_error("Invalid simulation area");
    Terrain terrain{domain / (resolution - 3)};
    read(source, terrain.height.data(), terrain.height.size());
    std::vector<glm::vec4> particles(count);
    read(source, particles.data(), particles.size());

    MPMEngine engine;
    engine.domainSize = {domain, domain, domain};
    engine.cellSize = 0.052f;
    engine.maxParticles = capacity;
    engine.numSubsteps = 12;
    engine.flip_ratio = -1.0f;
    engine.init(ctx.device, ctx.allocator, ctx.descriptorPool, ctx.commandPool, ctx.computeQueue, "shaders");
    MaterialParams snow{};
    snow.mu = calcMu(5e4f, 0.3f);
    snow.lambda = calcLambda(5e4f, 0.3f);
    snow.rho0 = 300.0f;
    snow.model = uint32_t(MaterialModel::DRUCKER_PRAGER);
    snow.M_friction = snowfall ? 0.94f : 0.78f;
    snow.q_cohesion = snowfall ? 1600.0f : 1000.0f;
    engine.setMaterials({snow});
    const glm::vec4 fallingVelocity(0.0f, -0.65f, 0.0f, 0.0f);
    if (count)
        engine.appendParticles(particles, std::vector<glm::vec4>(count, snowfall ? fallingVelocity : glm::vec4(0.0f)));

    auto field = terrain.sdf();
    auto fieldIndex = engine.uploadColliderMeshSDF(field);
    ColliderSet floor;
    const glm::quat identity(1, 0, 0, 0);
    floor.addMeshSDF(fieldIndex, field, {}, identity, {}, {}, 0.0f, snowfall ? 1.95f : 1.55f);

    glm::vec2 blade(input.startX, input.startZ);
    int settled = 0;
    std::vector<glm::vec4> incoming;
    Command request;
    while (std::cin.read(reinterpret_cast<char*>(&request), sizeof(request))) {
        const bool emit = request.type == EMIT && snowfall;
        if (request.type > PARK || (request.type == PARK && snowfall) || (request.type == EMIT && !snowfall)
                || !std::isfinite(request.x) || !std::isfinite(request.z) || !std::isfinite(request.bladeWidth)
                || request.grainCount > maxEmission || (request.grainCount && !emit))
            throw std::runtime_error("Invalid snow simulation command");
        if (request.grainCount) {
            incoming.resize(request.grainCount);
            read(std::cin, incoming.data(), incoming.size());
            engine.appendParticles(incoming, std::vector<glm::vec4>(incoming.size(), fallingVelocity));
            count = engine.liveParticleCount();
            particles.resize(count);
        }
        glm::vec2 goal = glm::clamp(glm::vec2(request.x, request.z), glm::vec2(0.15f), glm::vec2(domain - 0.15f));
        if (request.type == PARK) blade = goal;
        const float width = request.bladeWidth > 0
            ? std::clamp(request.bladeWidth, 0.04f, domain * 0.18f) : input.bladeWidth;
        const int steps = request.type == SETTLE ? (snowfall ? 6 : 3) : 2;
        for (int step = 0; count && step < steps; ++step) {
            glm::vec2 motion = goal - blade;
            float distance = glm::length(motion);
            ColliderSet colliders = floor;
            if (!snowfall && (request.type == PUSH || request.type == SETTLE) && distance > 0.005f) {
                glm::vec2 direction = motion / distance;
                glm::vec2 change = direction * std::min(distance, 0.024f);
                float previous = terrain.at(blade.x, blade.y);
                blade += change;
                float ground = terrain.at(blade.x, blade.y);
                float yaw = std::atan2(-direction.y, direction.x);
                auto rotation = glm::angleAxis(yaw, glm::vec3(0, 1, 0));
                colliders.addBox({blade.x, ground + input.bladeHeight - 0.026f, blade.y},
                    {0.043f, input.bladeHeight, width}, 0.0f, 0.45f,
                    {change.x / dt, std::clamp((ground - previous) / dt, -2.0f, 2.0f), change.y / dt}, rotation);
                settled = 0;
            } else if (request.type == SETTLE) {
                ++settled;
            }
            engine.setColliders(colliders);
            auto command = ctx.beginCmd();
            engine.step(command, dt);
            ctx.submitCmd(command);
        }
        if (count) ctx.readBuffer(engine.getPositionBuffer(), 0, particles.data(), count * sizeof(glm::vec4));
        for (const auto& p : particles) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z) || !std::isfinite(p.w))
                throw std::runtime_error("Snow simulation became unstable");
        }
        uint32_t header = settled >= (snowfall ? 54 : 12) || (request.type == SETTLE && !count)
            ? count | finished : count;
        std::cout.write(reinterpret_cast<const char*>(&header), sizeof(header));
        if (count) std::cout.write(reinterpret_cast<const char*>(particles.data()), count * sizeof(glm::vec4));
        std::cout.flush();
        if (header & finished) break;
    }
    engine.cleanup();
}
}

std::vector<uint32_t> DefineShaderCompiler::compile(const std::string& name, const Defines& defines, bool vertex) {
    if (vertex || (name != "mpm_p2g.comp" && name != "mpm_g2p.comp"))
        throw std::runtime_error("Unexpected Nebula compute shader");
    return loadShader(name, defines);
}

std::vector<uint32_t> ForceShaderCompiler::compile(const std::vector<std::shared_ptr<Force>>& forces,
                                                  const std::string& name, const Defines& defines) {
    if (!forces.empty() || name != "mpm_grid_update.comp")
        throw std::runtime_error("Snow Shaker uses a fixed gravity shader");
    return loadShader(name, defines);
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 2) return 2;
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    HeadlessCtx ctx;
    try {
        std::ifstream input(std::filesystem::path(argv[1]), std::ios::binary);
        if (!input) throw std::runtime_error("Could not open snow simulation input");
        ctx.init();
        run(ctx, input);
        ctx.cleanup();
    } catch (const std::exception& error) {
        std::cerr << "Nebula: " << error.what() << '\n';
        return 1;
    }
}
