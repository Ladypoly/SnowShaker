# Snow Shaker for Blender 5.3

Sprinkle snow onto a Blender scene, shovel paths, and bake the result into editable meshes with packed UVs. Snow Shaker draws a lightweight preview while you paint and builds the Geometry Nodes surface on release.

[Download Snow Shaker 1.6.0](https://github.com/Ladypoly/SnowShaker/releases/tag/v1.6.0)

![Live Snowfall in Blender 5.3 lays snow across a miniature clearing. Live Shovel pushes the snow into a bank and settles it into an editable mesh.](docs/showcase.webp)

## Install

1. Open **Edit → Preferences → Get Extensions** in Blender 5.3.
2. Open the menu at the top right, choose **Install from Disk**, and select the ZIP.
3. In the 3D Viewport, press **N** in Object Mode and open **Snow Shaker**.

## Use

- Click **Brush Snow** in the sidebar to turn it on. Hold or drag to see falling and settled flakes drawn as soft sprites. Release to build the mesh. Keep the snow preview selected to merge the next stroke into it, or deselect it to start another object.
- Toggle **Live Snowfall** for Nebula-driven snowfall. Hold or drag over a local area to drop grains onto exposed surfaces and watch them settle. Release to build or extend an editable Snow Preview. Start a new stroke to move to another area. Live Snowfall samples the top exposed surface in each column and runs on Windows x64 with a Vulkan 1.2 GPU.
- Select a snow preview and toggle **Shovel Snow** to clear a path and push snow into banks. Small snow puffs mark the stroke while you drag. Click an active brush again to turn it off.
- Toggle **Live Shovel** on a selected snow preview to push shaded snow clumps with the brush. Release to settle the pile and rebuild the same editable Snow Preview. This mode simulates a local patch on one connected surface per stroke and requires Windows x64 with a Vulkan 1.2 GPU. Take a new stroke to work farther along the surface. [Nebula](https://github.com/20niship/nebula)
- Press **F** in the viewport to resize. Click to accept the size and keep the brush on. **Enter** accepts the current stroke or resize and turns the brush off. **Esc** or **right-click** cancels it and turns the brush off.
- **Cover Selected** sprinkles the visible objects you selected in one pass. The extension sets sampling detail automatically. Use the brush up close to catch fine branches and narrow rails.
- **Adjust Snow** changes depth and retained coverage on a selected preview. **More Settings** shows the controls for patch size, variation, and smoothing. You can restore the original deposits with Retained Coverage. Shoveled areas stay clear.
- **Remove Bottom** in the **Snow Shaker Surface** Geometry Nodes modifier removes underside faces before subdivision and keeps the top and side walls. Leave it off for a closed mesh.
- **Bake & UV Unwrap** applies the surface and packs UVs on selected previews. Use Blender's regular mesh tools after baking.

Snow falls along world Z and uses evaluated scene surfaces, including visible instances. Small disconnected patches are skipped. For previews generated with an older cutoff, **Clean Loose Snow** applies the current default.

## Build and verify

Run these commands from this folder with Blender 5.3.

```text
blender --command extension build --source-dir extension --output-dir .
blender --command extension validate snow_shaker-1.6.0.zip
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
