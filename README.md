# frame-warp-zzz

> ## ⚠️ DISCLAIMER: THIS IS NOT A MOD YOU SHOULD PLAY WITH
> This is a **scratch experiment**, published so the next person does not have to start from zero.
> It **works technically** (NVIDIA Reflex 2 *Frame Warp* runs inside Zenless Zone Zero, every 3D frame is warped,
> no crash), but in our test it was **unplayable**: it looked like bad frame generation and made the tester dizzy.
> - It loads NVIDIA's `nvngx_latewarp.dll` (taken from another game) into ZZZ and changes every frame. Mods of any kind
>   are against the game's terms of service. **If you try it, use a throwaway account. Your risk, not ours.**
> - It is not a release. There is no installer and no support. The code is research code with long comments.
> - `nvngx_latewarp.dll` is NVIDIA's and is **not included**. See "Getting NVIDIA's file" below.

> **Looking for a general tool instead?** See **XPAR** ("FrameWarp") by xPoiler:
> https://github.com/xPoiler/Reshade-Asynchronous-Reprojection. It is a ReShade add-on (GPL-3.0) for asynchronous
> reprojection in many DX11 / DX12 / Vulkan games, with optional NVIDIA Latewarp. Its README describes HUD handling
> and options for third-person characters, which are exactly the two things this experiment lacked. We have not tried
> XPAR in ZZZ, and its README does not mention ZZZ.

Free to use. Made with the help of Claude (Anthropic).

---

## 1. What was tried, in one paragraph

Reflex 2 Frame Warp ("late warp") takes the finished frame and its depth, and re-projects it to a *newer* camera
just before it is shown, so camera turns reach the screen sooner. NVIDIA ships it in first-person shooters, which
feed it the newest mouse input. Zenless Zone Zero has no Frame Warp, but it does use NVIDIA Streamline (for DLSS and
Reflex), so the camera matrices and the depth buffer are handed to NVIDIA every frame anyway. We hooked those
Streamline calls inside a DX12 mod loader (XXMI-Libs, DX12 fork), copied the depth, and ran NVIDIA's
`nvngx_latewarp.dll` at present time. ZZZ's camera is a smoothed third-person follow camera, so it does not follow the
mouse 1:1. We therefore warped to the camera **predicted one frame ahead from its own motion**, not to the newest mouse.

## 2. Result

| | |
|---|---|
| Does the warp run in the game? | **Yes.** 14,434 frames warped in a ~9 min test (identity mode) and 12,699 in a ~6 min test (predict mode). No crash or freeze with the final build. NVIDIA's feature start costs one ~97 ms frame, once. |
| Is the prediction good? | **Yes.** Logged in the game, for turning frames: angle between the warped view and the camera the game really drew next = **median 0.17°** (no warp: 1.30°). The warp was worse than no warp in 1.4% of turning frames (949 turning frame pairs of 12,742). |
| Frame pacing cost | Measured in **identity mode only**: none visible at a 60 fps cap (frames over 25 ms: 0.74% with the warp, 0.59% and 1.80% in two earlier runs without it, with the GPU on a lower power profile then). Predict-mode pacing and the GPU cost of the warp were not measured. |
| Is it playable? | **No.** "So weird, like bad frame gen", "makes me dizzy". All three of these at once: the **HUD and text swim** (they are warped with the picture), the **outline around the character shimmers**, and some frames **feel off**. |

Why we think it is unplayable (reasons 1 and 2 are built into this game; 3 is a bug that can be fixed):
1. **No UI layer.** With Frame Generation off (how we played), ZZZ tags no HUD-less colour and no UI for
   Streamline. Whether it does with Frame Generation on was not checked. The whole back buffer, HUD included, gets warped. Frame Warp needs either the HUD-less
   picture or a UI colour+alpha to keep the HUD still.
2. **Third-person orbit camera.** The camera circles the character (about 3.6 units behind the pivot at level pitch).
   Every predicted frame moves the *eye*, not only the view direction, so areas behind the character are uncovered
   every frame and must be invented. In a first-person shooter the eye barely moves.
3. **Camera cuts and skill cameras were not filtered.** Some frames were pushed up to 34°. Also, `k = lead / step`
   swung from 0.33 to 4.0 when the CPU time between two camera updates jittered (see "Ideas" below).

## 3. What ZZZ hands to NVIDIA Streamline (measured, game version 3.4, Streamline 2.12)

We used a read-only probe build that logged every Streamline call.
- `slSetConstants`: once per rendered 3D frame. None in menus or loading screens, so about 80% of presents have
  one. Every matrix is finite and orthonormal.
  - Unity conventions: up = +Y, left-handed (`right × up = −fwd`), `depthInverted = 1`, no jitter in the projection
    (it is in `jitterOffset`), `cameraMotionIncluded = 1`.
  - near 0.01–0.1, far 2000–6000.
  - Viewport ids 2 and 3.
  - The FOV changes often (dynamic FOV): ~15% of frames in our capture.
- `slSetTagForFrame` every frame:
  - **Depth**: `R32G8X24_TYPELESS` (19), render resolution (1280x832 at DLSS Performance for 2560x1664), lifecycle
    *only valid now*, state `0xAC3` (it already includes COPY_SOURCE).
  - MotionVectors (format 33).
  - ScalingInputColor / ScalingOutputColor (format 27).
  - **No UI or HUD-less tag.**
- `slEvaluateFeature(DLSS)`: once a frame.
- Reflex markers: complete (simulation, render submit and present start/end, on 2 threads). The marker frame id
  equals the constants' frame token.
- The game gives **no** `pathsToPlugins` to `slInit`. `slInit` comes early: a hook put in at `sl.interposer.dll`
  load caught it in the game. A hook put in after the loader's config load came too late in our harness copy of the
  game's order. Such a late hook was never tried in the game itself.

## 4. How much could it ever win? (measured from the Reflex markers)

At 60 fps (16.67 ms a frame):

| From → to | Time |
|---|---|
| `sim_start` → `present_start` (camera age when the loader presents) | 21–22 ms median |
| `sim_end` → `present_start` | 4–5 ms |
| Inside the Present call (limiter wait), so the age at `present_end` | +9–10 ms, 31 ms in all |

So a warp at the present hook can win **between ~5 and ~21 ms**, depending on where in the simulation the camera is
fixed (we could not tell). It could reach ~31 ms if the warp ran after the limiter's wait. That would need
restructuring the frame pacing and was not tried.

## 5. The camera (why "newest mouse" does not fit ZZZ)

Measured with a raw-input logger next to the probe, mouse only, through a game stream (Sunshine/Moonlight):
- One frame of mouse explains only 18–33% of the yaw step. 12 frames of mouse explain 79%: the camera is
  **smoothed**.
- In fights the camera turns on its own: ~3000° of turning with zero mouse input.
- The camera predicts itself well: next yaw step ≈ 1.02 × last − 0.14 × the one before (R² 0.93).
- Replay (`tools/warp_replay.py`: predictor fitted on capture 1, scored on capture 2), error in pixels at 2560 wide,
  one frame ahead, turning frames:

  | | no warp (median / 90th pct) | predicted (median / 90th pct) |
  |---|---|---|
  | at the character | 16.1 / 68.9 | 3.3 / 43.5 |
  | far point | 7.9 / 59.8 | 1.5 / 12.4 |

  The cost is a one-frame **overshoot when a turn stops** (0.6% of frames, large far away).
  A rotation-only warp (no eye movement) is **worse than no warp** at the character: the orbit eye matters.

## 6. Two bugs that will bite anyone doing this inside a mod loader (and one design note)

These are the most reusable part of this repo.

1. **NGX finds feature DLLs only at the process's FIRST init.**
   - `NVSDK_NGX_D3D12_Init` scans for `nvngx_*.dll` once, in the `PathListInfo` of the **first** init in the
     process. In ZZZ that is Streamline's (the game folder). A second init (yours), with your own folder, is accepted
     (returns 1) but never rescans.
   - `CreateFeature` then fails with `0xBAD0000B` (`FAIL_UnableToInitializeFeature`). The NGX log says
     `nvngx_latewarp.dll doesn't exist in any of the search paths`.
   - Also, the context keeps the **game's** app id.
   - Fix: hook `slInit` and append your folder to `Preferences.pathsToPlugins`. If the game gave none, put the folder
     of `sl.interposer.dll` first, which is what Streamline uses by default. Streamline passes those paths to its
     NGX init (`sl.common/commonEntry.cpp`).
   - Because the game calls `slInit` before any D3D call, the hook must go in at `sl.interposer.dll` load, before
     the loader's own config load. We read the one ini key at DLL load.
   - Repro without any game: `tools/ngx-first-init-repro/m2.cpp`. The first init names a folder without the file:
     `0xBAD0000B`. With both folders: works, also under the game's app id.
2. **The NGX context lives on the loader's PROXY device.**
   - Streamline got the game's device, which in a wrapping mod loader is the loader's proxy. So latewarp's
     descriptor heaps are the loader's proxy heaps.
   - Recording the evaluate on a **real** command list passes proxy pointers to `SetDescriptorHeaps`. In the
     harness that is an access violation in D3D12Core; in the game, a permanent freeze at the first warp.
   - Fix: record the warp on a command list of the **proxy** device and execute it through the loader's proxy queue,
     the same way the game's DLSS lists go.
   - The repro is a harness option `fw-ngx-first`: a fake Streamline makes the first NGX init on the proxy device.
Design note (not a bug we hit): the depth tag is *only valid now*. So we copy plane 0 of the `R32G8X24_TYPELESS`
depth into our own `R32_FLOAT` texture **inside `slSetTagForFrame`**, on the game's list. Whether the warp used the
depth correctly in the game was never checked separately (see UNTESTED).

## 7. How the build works (in `loader-patch/02-frame-warp-on-v21.0.diff`)

- `DirectX11/dx12/StreamlineProbe.cpp`:
  - inline hooks (SafetyHook) on `slSetConstants`, `slSetTagForFrame`, `slEvaluateFeature`,
    `slGetFeatureFunction` and `slInit`;
  - the read-only probe logger (`[Rendering] dx12_sl_probe = 1`, CSV files).
- `DirectX11/dx12/FrameWarp.cpp`:
  - camera ring, depth copy at tag time, pass-through rules (reset flag, viewport change, gap of 50 ms or more, no
    new frame);
  - the predictor: rotation extrapolated on the logged axes (axis-angle, so roll works), eye = pivot moving at its
    last speed + an orbit arm fitted from captures;
  - the warp at present on a proxy list, and the report lines.
- `DirectX11/dx12/framewarp_ngx/`:
  - `fw_ngx.dll`, a small /MD helper that holds the NGX SDK, because the loader is /MT;
  - `latewarp.h/.cpp` from chasmlol's add-on (MIT, licence beside it).
- `DirectX11/DLLMainHook.cpp`: an early read of `dx12_frame_warp` at DLL load, for the slInit hook.
- `tools/harness/dx12/`:
  - a fake Streamline (`fake_sl.cpp`, `fake_sl_ngx.cpp`) and checks `frame-warp-off`, `-identity`, `-predict`,
    `-slinit` and `-ngx-first`;
  - a watchdog that writes a minidump on a hang or a crash.
- ini keys (`[Rendering]`):
  - `dx12_frame_warp = 0 | identity | predict`;
  - `dx12_frame_warp_lead_ms = 16`;
  - `dx12_frame_warp_dll_dir = <folder with nvngx_latewarp.dll>`;
  - `dx12_frame_warp_log = 1` (writes `framewarp.csv`).
- *identity* runs the whole warp with the target camera equal to the rendered camera. It is the plumbing test: the
  picture should not change.

## 8. Building it

1. Clone the XXMI-Libs DX12 fork at tag **v3.0.1** (`426d5c2a`):
   https://github.com/myparsleycat/XXMI-Libs-Package-Forked
2. `git apply loader-patch/01-our-loader-v21.0-on-v3.0.1.diff`. This is our community loader line ("v21.0"), which
   the experiment was built on. It has its own changes unrelated to Frame Warp.
3. `git apply loader-patch/02-frame-warp-on-v21.0.diff`.
4. Build like the fork (VS 2026 / MSVC 14.52 was used). Build `fw_ngx.dll` with
   `DirectX11/dx12/framewarp_ngx/build-fw-ngx.bat`. It needs the NGX SDK (`nvsdk_ngx_d.lib` and headers, from NVIDIA's
   Streamline 2.12 repository, `external/ngx-sdk`; not included). Paths in the .bat files are placeholders.
5. Put `fw_ngx.dll` next to the loader's `d3d11.dll`. Point `dx12_frame_warp_dll_dir` at a folder holding
   `nvngx_latewarp.dll`, which is never next to the game.

## 9. Getting NVIDIA's file

`nvngx_latewarp.dll` ships with **THE FINALS** (free to play), at
`Engine\Plugins\Runtime\Nvidia\StreamlineCore\Binaries\ThirdParty\Win64\nvngx_latewarp.dll`.
- We used v310.7.0, sha256 `4cd075c1602458f731480db39c8c84965fb15c36e77c5ecc3304a6c199a893d2`.
- chasmlol's add-on README explains how to fetch only that file with DepotDownloader.
- It runs on RTX 40-series too, not only on 50-series: tested on an RTX 4070 Ti SUPER, driver 595.97.
- **Do not redistribute it.**

## 10. Tools (`tools/`, Python 3, standard library only)

The scripts still carry their original comments. Paths there are placeholders.

| Script | What it does |
|---|---|
| `probe_verdict.py` | Reads a probe capture: constants sanity, tags by type, evaluations, markers, an orbit fit in 2 s windows. |
| `orbit_model.py` | Fits the orbit arm (eye = pivot + right·r + up·u(s) + fwd·f(s), s = sin pitch). Scores no warp / rotation only / orbit / orbit + pivot speed in pixels. |
| `input_log.py` | Raw-input mouse and XInput logger with QPC stamps that match the probe's. It must run **elevated** to see input while an elevated game is in front. |
| `input_vs_camera.py` | Mouse versus camera: delay scan, gain, R² per window. |
| `pipeline_latency.py` | Reflex marker spans per frame id: camera age at present. |
| `warp_replay.py` | Replays a capture with the predictor fitted on another. Pixel error by kind of motion (steady, start, stop, reversal, fight); pass-through counts. |
| `ngx-first-init-repro/m2.cpp` | The standalone repro of bug 1 (made from our first milestone test, so it still prints "M1"): DLSS + latewarp on one device, with a choice of first-init paths and app id. Needs `fw_ngx.dll` from patch 02 in its parent folder, the NGX SDK, a copy of `nvngx_dlss.dll` and `nvngx_latewarp.dll`. Arguments: `m2.exe <feature dir> <out dir> [--debug] [--dlss-dir <dir>] [--extra-dir <dir>] [--app-id <n>]`. |

## 11. UNTESTED (read this before trusting anything above)

- The GPU cost of the warp at 2560x1664 (only frame pacing at a 60 fps cap was looked at, in identity mode).
- Whether the warp used the copied depth correctly in the game. All harness scenes are near-pure rotation, where a
  bad depth would hardly show.
- Predict mode under the D3D12 debug layer, and at game sizes in the harness.
- Mods that act on NGX's own dispatches (they now go through the loader's proxy list).
- Depth tags with a sub-rectangle, other tagged states, back buffer formats other than R8G8B8A8_UNORM, size changes
  in the game.
- Frame Generation on.
- A config reload (F10) while the warp is on.

## 12. Ideas if you want to continue (none tried)

- **Look at XPAR first** (link at the top). Its README describes finding the HUD from the upscaler output with a
  camera-motion check, keeping still what a third-person camera turns around, and a memory of the background for
  uncovered areas. Those are the fixes for both of the reasons this experiment was unplayable. It is GPL-3.0, like
  the loader.
- **HUD:**
  - copy the DLSS output (ScalingOutputColor, valid at evaluate time) as the HUD-less picture;
  - check whether ZZZ's post-processing runs before or after it;
  - warp that copy, then put the UI back on top, either by redrawing the loader-visible UI draws or by a per-pixel
    difference with the back buffer. This is the big one.
- **Camera cuts:** treat a turn of more than a few degrees per frame as a reset and pass the frame through.
- **Use a fixed `k = 1`** (predict one game step), not `lead / measured CPU step`.
- **Damp the overshoot at stops,** or blend toward no warp when the predicted turn is shrinking.
- **Use half strength** (`dx12_frame_warp_lead_ms = 8`): half the artifacts and half the gain.
- **Warp after the limiter's wait** for the full ~31 ms.
- **Add mouse input at turn starts,** where self-prediction cannot help. It helped the median, but hurt the 90th
  percentile in our 40 s fit.

## Credits and licences

- **XXMI-Libs DX12 fork** and the XXMI / 3DMigoto authors: the loader this is built into (GPL-3.0). Our patches are
  GPL-3.0 as well; see `LICENSE`. Thank you for the fork and the work behind it.
- **chasmlol, [reflex2-framewarp-reshade](https://github.com/chasmlol/reflex2-framewarp-reshade)** (MIT): the `latewarp.h/.cpp` NGX wrapper and the idea of using THE FINALS'
  runtime outside THE FINALS. Its licence is kept at `DirectX11/dx12/framewarp_ngx/LICENSE` inside the patch.
- **NVIDIA:**
  - Streamline 2.12 headers (MIT), inside the patch;
  - the NGX SDK (not included);
  - `nvngx_latewarp.dll` (not included, NVIDIA's property).
- Zenless Zone Zero is HoYoverse's. This project is not affiliated with HoYoverse or NVIDIA.

Free to use. Made with the help of Claude (Anthropic).
