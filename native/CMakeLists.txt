cmake_minimum_required(VERSION 3.22)
project(snow_shaker_nebula LANGUAGES CXX)

find_package(Vulkan REQUIRED COMPONENTS glslc)
find_path(GLM_INCLUDE glm/glm.hpp REQUIRED)
find_path(TINYOBJ_INCLUDE tiny_obj_loader.h REQUIRED)
set(NEBULA_ROOT "" CACHE PATH "Pinned Nebula checkout with its VulkanMemoryAllocator submodule")
set(NEBULA_SOURCE "${NEBULA_ROOT}/src")
set(SHADER_SOURCE "${NEBULA_ROOT}/shaders")

add_executable(snow_shaker_nebula live_shovel.cpp
    "${NEBULA_ROOT}/tests/helpers/HeadlessCtx.cpp"
    "${NEBULA_SOURCE}/engine/MPMEngine.cpp"
    "${NEBULA_SOURCE}/engine/ParticleGridEngine.cpp"
    "${NEBULA_SOURCE}/engine/EngineBase.cpp"
    "${NEBULA_SOURCE}/engine/BoundaryParticles.cpp"
    "${NEBULA_SOURCE}/core/AttributeBuffer.cpp"
    "${NEBULA_SOURCE}/core/ComputePipeline.cpp"
    "${NEBULA_SOURCE}/core/Collider.cpp")
target_compile_features(snow_shaker_nebula PRIVATE cxx_std_20)
target_compile_options(snow_shaker_nebula PRIVATE /utf-8)
target_compile_definitions(snow_shaker_nebula PRIVATE NOMINMAX GLM_ENABLE_EXPERIMENTAL)
target_include_directories(snow_shaker_nebula PRIVATE
    "${NEBULA_ROOT}/tests/helpers" "${NEBULA_SOURCE}" "${NEBULA_SOURCE}/core" "${NEBULA_SOURCE}/engine"
    "${NEBULA_ROOT}/third_party/VulkanMemoryAllocator/include" "${GLM_INCLUDE}" "${TINYOBJ_INCLUDE}")
target_link_libraries(snow_shaker_nebula PRIVATE Vulkan::Vulkan)
set_property(TARGET snow_shaker_nebula PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

# This worker uses one fixed gravity force. Compile that variant at build time.
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${SHADER_SOURCE}/mpm_grid_update.comp")
file(READ "${SHADER_SOURCE}/mpm_grid_update.comp" grid)
string(REPLACE "// FORCE_AUTOGEN_BEGIN" "v.y -= 9.8 * pc.dt;" grid "${grid}")
# Coulomb contact needs inward motion. Dampen residual sliding in the narrow contact layer too.
string(REPLACE "      if(sdf <= band) {" [=[
      if (ctype == COLL_MESH_SDF) {
        bool pushing = pc.colliderCount > 1u;
        float contact = 1.0 - smoothstep(0.0, (pushing ? 2.0 : 2.8) * pc.cellSize, sdf);
        vec3 relative = v - vColl;
        float normalSpeed = dot(relative, col_n);
        vec3 tangent = relative - normalSpeed * col_n;
        v -= tangent * (1.0 - exp(-(pushing ? 64.0 : 145.0) * contact * pc.dt));
        if (!pushing)
          v -= min(0.0, normalSpeed) * col_n * (1.0 - exp(-24.0 * contact * pc.dt));
      }
      if(sdf <= band) {
]=] grid "${grid}")
file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/shaders")
file(GENERATE OUTPUT "${CMAKE_BINARY_DIR}/mpm_grid_update.comp" CONTENT "${grid}")
file(GLOB includes CONFIGURE_DEPENDS "${SHADER_SOURCE}/*.glsl")
foreach(shader mpm_zero_grid mpm_sort_hist mpm_sort_scan mpm_sort_scatter
               mpm_bounds mpm_bounds_finish mpm_p2g mpm_g2p mpm_grid_update)
    set(source "${SHADER_SOURCE}/${shader}.comp")
    if(shader STREQUAL "mpm_grid_update")
        set(source "${CMAKE_BINARY_DIR}/${shader}.comp")
    endif()
    set(output "${CMAKE_BINARY_DIR}/shaders/${shader}.comp.spv")
    add_custom_command(OUTPUT "${output}" DEPENDS "${source}" ${includes} VERBATIM
        COMMAND Vulkan::glslc --target-env=vulkan1.2 -O -DP2G_WG=128 "-I${SHADER_SOURCE}" "${source}" -o "${output}")
    list(APPEND shaders "${output}")
endforeach()
add_custom_target(shaders DEPENDS ${shaders})
add_dependencies(snow_shaker_nebula shaders)
install(TARGETS snow_shaker_nebula RUNTIME DESTINATION .)
install(FILES ${shaders} DESTINATION shaders)
install(FILES "${NEBULA_ROOT}/LICENSE" DESTINATION licenses RENAME Nebula.txt)
install(FILES "${NEBULA_ROOT}/third_party/VulkanMemoryAllocator/LICENSE.txt" DESTINATION licenses RENAME VMA.txt)
install(FILES "${GLM_INCLUDE}/copying.txt" DESTINATION licenses RENAME GLM.txt)
install(FILES "${TINYOBJ_INCLUDE}/LICENSE" DESTINATION licenses RENAME tinyobjloader.txt)
