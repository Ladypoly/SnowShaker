# Snow Shaker for Blender 5.3

Sprinkle snow onto a Blender scene, shovel paths, and bake the result into editable meshes with packed UVs. Geometry Nodes rounds the snow and controls its depth as flakes accumulate.

[Download Snow Shaker 1.3.0](snow_shaker-1.3.0.zip)

## Install

1. Open **Edit → Preferences → Get Extensions** in Blender 5.3.
2. Open the menu at the top right, choose **Install from Disk**, and select the ZIP.
3. In the 3D Viewport, press **N** in Object Mode and open **Snow Shaker**.

## Use

- **Brush Snow** activates the snow brush. Hold or drag to watch flakes fall and build a surface. Release to finish the stroke. The tool stays active for another stroke.
- Press **F** in the viewport and move the mouse to resize. Click or press **Enter** to accept. **Esc** cancels the resize or an active stroke.
- Select a snow preview and use **Shovel Snow** to clear a path and push snow into banks. The shovel uses the same brush radius.
- **Cover Scene** sprinkles the visible scene in one pass. Enable **Selected Objects Only** to limit this pass to a selection. The extension sets sampling detail automatically. Use the brush up close to catch fine branches and narrow rails.
- **Adjust Snow** changes depth and retained coverage on a selected preview. **More Settings** shows the controls for patch size, variation, and smoothing. You can restore the original deposits with Retained Coverage. Shoveled areas stay clear.
- **Bake & UV Unwrap** applies the surface and packs UVs on selected previews. Use Blender's regular mesh tools after baking.

Snow falls along world Z and uses evaluated scene surfaces, including visible instances. Small disconnected patches are skipped. For previews generated with an older cutoff, **Clean Loose Snow** applies the current default.

## Build and verify

Run these commands from this folder with Blender 5.3.

```text
blender --command extension build --source-dir extension --output-dir .
blender --command extension validate snow_shaker-1.3.0.zip
```

Install the ZIP in the default user extension repository, then run the checks.

```text
blender --background --factory-startup --python-exit-code 1 --python smoke_test.py
blender --factory-startup --enable-event-simulate --python viewport_test.py
```
