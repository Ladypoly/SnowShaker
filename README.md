# Snow Shaker for Blender 5.3

Sprinkle snow onto a Blender scene, shovel paths, and bake the result into editable meshes with packed UVs. Snow Shaker draws a lightweight preview while you paint and builds the Geometry Nodes surface on release.

[Download Snow Shaker 1.7.3](https://github.com/Ladypoly/SnowShaker/releases/tag/v1.7.3)

![Snow grips a slope during Live Snowfall, Live Shovel centers its simulation after the viewport pans, and two touching snow shells fuse into one editable mesh.](docs/showcase.webp)

## Install

1. Open **Edit → Preferences → Get Extensions** in Blender 5.3.
2. Open the menu at the top right, choose **Install from Disk**, and select the ZIP.
3. In the 3D Viewport, press **N** in Object Mode and open **Snow Shaker**.

## Use

- Use **Brush Snow** for regular snowfall. Hold or drag to drop particles with large camera-facing flakes. Release to build the mesh. Keep the Snow Preview selected to merge the next stroke into it, or deselect it to start another object.
- Toggle **Live Snowfall** for Nebula-driven snowfall. Hold or drag over a local area to drop grains onto exposed surfaces and watch them settle. Release to build an editable Snow Preview. Keep it selected and paint again to build higher piles on the existing snow. Live Snowfall samples the top exposed surface in each column and runs on Windows x64 with a Vulkan 1.2 GPU.
- Select a snow preview and toggle **Shovel Snow** to clear a path and push snow into banks. Small snow puffs mark the stroke while you drag. Click an active brush again to turn it off.
- Toggle **Live Shovel** on a selected Snow Preview to start the simulation. Drag to push snow as many times as you like within the patch. Press **Enter** or click **Live Shovel** again to settle the pile and rebuild the preview. **Esc** or right-click cancels the session. Live Shovel requires Windows x64 with a Vulkan 1.2 GPU. [Nebula](https://github.com/20niship/nebula)
- The live modes center their working area on the surface in the middle of the viewport when the simulation starts. The teal outline shows the active area. Pan or orbit before starting the next stroke or shovel session to work somewhere else.
- Press **F** in the viewport to resize. Click to accept the size and keep the brush on. **Enter** accepts the current stroke or resize and turns the brush off. **Esc** or **right-click** cancels it and turns the brush off.
- **Cover Selected** sprinkles the visible objects you selected in one pass. The extension sets sampling detail automatically. Use the brush up close to catch fine branches and narrow rails.
- New snow closes short supported seams and merges touching deposits into connected mesh shells, including where snow on a step overlaps the snow beside it. The mesh hides tiny loose pieces and rounds outer edges and shoveled rims.
- The Geometry Nodes surface also fuses closed shells that overlap as you adjust Snow Depth. **Bake & UV Unwrap** applies those joins to the editable mesh.
- **Adjust Snow** changes depth and retained coverage on a selected preview. Use **Fill Gaps & Round Edges** to rebuild an existing preview. **More Settings** shows the controls for patch size, variation, and smoothing.
- **Remove Bottom** in the **Snow Shaker Surface** Geometry Nodes modifier removes underside faces before subdivision and keeps the top and side walls. Leave it off for a closed mesh.
- **Bake & UV Unwrap** applies the surface and packs UVs on selected previews. Use Blender's regular mesh tools after baking.

Snow falls along world Z and uses evaluated scene surfaces, including visible instances. Small disconnected patches are skipped. For previews generated with an older cutoff, **Clean Loose Snow** applies the current default.

## Build and verify

Run these commands from this folder with Blender 5.3.

```text
blender --command extension build --source-dir extension --output-dir .
blender --command extension validate snow_shaker-1.7.3.zip
```

To include Live Snowfall and Live Shovel in a Windows build, build the native worker first. Clone Nebula at commit
`7e1d65f9e6e1f02cbd32d040f95e394555c221eb` and initialize its `third_party/VulkanMemoryAllocator`
submodule. Use MSVC, the Vulkan SDK with `glslc`, and GLM and tinyobjloader source checkouts.

```text
cmake -S native -B build-nebula -A x64 -DNEBULA_ROOT=path/to/nebula -DGLM_INCLUDE=path/to/glm -DTINYOBJ_INCLUDE=path/to/tinyobjloader
cmake --build build-nebula --config Release
cmake --install build-nebula --config Release --prefix extension/nebula_runtime
```

The install step stages the worker, precompiled shaders, and dependency notices. Builds without the
worker still support the regular Snow Shaker tools.

Install the ZIP in the default user extension repository, then run the checks.

```text
blender --background --factory-startup --python-exit-code 1 --python smoke_test.py
blender --factory-startup --enable-event-simulate --python viewport_test.py
```
