# Snow Shaker for Blender 5.3

Sprinkle snow onto a Blender scene, shovel paths, and bake the result into editable meshes with packed UVs. Snow Shaker draws a lightweight preview while you paint and builds the Geometry Nodes surface on release.

[Download Snow Shaker 1.4.1](https://github.com/Ladypoly/SnowShaker/releases/tag/v1.4.1)

![An animated Blender demo of painting snow, releasing to create a mesh, then adding a second stroke to the same snow object](docs/showcase.webp)

## Install

1. Open **Edit → Preferences → Get Extensions** in Blender 5.3.
2. Open the menu at the top right, choose **Install from Disk**, and select the ZIP.
3. In the 3D Viewport, press **N** in Object Mode and open **Snow Shaker**.

## Use

- Click **Brush Snow** in the sidebar to turn it on. Hold or drag to see falling and settled flakes. Release to build the mesh. Keep the snow preview selected to merge the next stroke into it, or deselect it to start another object.
- Select a snow preview and toggle **Shovel Snow** to clear a path and push snow into banks. Click either active brush again to turn it off.
- Press **F** in the viewport to resize. Click to accept the size and keep the brush on. **Enter** accepts the current stroke or resize and turns the brush off. **Esc** cancels it and turns the brush off.
- **Cover Scene** sprinkles the visible scene in one pass. Enable **Selected Objects Only** to limit this pass to a selection. The extension sets sampling detail automatically. Use the brush up close to catch fine branches and narrow rails.
- **Adjust Snow** changes depth and retained coverage on a selected preview. **More Settings** shows the controls for patch size, variation, and smoothing. You can restore the original deposits with Retained Coverage. Shoveled areas stay clear.
- **Remove Bottom** in the **Snow Shaker Surface** Geometry Nodes modifier removes underside faces before subdivision and keeps the top and side walls. Leave it off for a closed mesh.
- **Bake & UV Unwrap** applies the surface and packs UVs on selected previews. Use Blender's regular mesh tools after baking.

Snow falls along world Z and uses evaluated scene surfaces, including visible instances. Small disconnected patches are skipped. For previews generated with an older cutoff, **Clean Loose Snow** applies the current default.

## Build and verify

Run these commands from this folder with Blender 5.3.

```text
blender --command extension build --source-dir extension --output-dir .
blender --command extension validate snow_shaker-1.4.1.zip
```

Install the ZIP in the default user extension repository, then run the checks.

```text
blender --background --factory-startup --python-exit-code 1 --python smoke_test.py
blender --factory-startup --enable-event-simulate --python viewport_test.py
```
