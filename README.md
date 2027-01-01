# Omarchy on VMware Fusion (Apple silicon)

Reproduce the fixes from an **aarch64 Omarchy 4.6.3** guest: accelerated Wayland clients, hardware-composited Chromium/Chrome, automatic resizing across multiple displays, stable VMware HD Audio playback and optional CPU Vulkan. This is guest-side setup, not GPU passthrough.

**Using a coding agent?** Give it [PROMPT.md](PROMPT.md) from a clone inside the guest. No previous VM, package cache or chat history is required. The build recipes are included; fetching their pinned sources and installing dependencies requires network access.

## Start here

Take a Fusion snapshot. Enable **Accelerate 3D Graphics** and configure Fusion to resize the guest rather than stretch it. In the guest, use your normal desktop account, not a root shell. Use a terminal inside Hyprland when possible. Python 3.11+, Git, pacman and makepkg are expected.

```sh
./vm-fixes check
./vm-fixes probe
```

`check` reports state, not a pass/fail verdict. `probe` opens a small Qt window for one second. It requires an actual **SVGA3D** client and at least five frame swaps, not just an accelerated compositor. It deliberately ignores the temporary software overrides. Run it on a visible workspace.

### Missing bar, dock or wallpaper

If the desktop is unusable, open a terminal or switch to a TTY and run `./vm-fixes rescue`. It installs a Quickshell wrapper in `~/.local/bin` and a user drop-in for `owed.service`. Only the Omarchy shell and wallpaper launch paths request CPU rendering; there is no session-wide setting. `~/.local/bin` must precede `/usr/bin` for Quickshell. From a TTY, log back in to apply it. From Hyprland it also tries to start a missing shell.

### Display and sound

```sh
./vm-fixes display audio
```

- **Display:** Uses installed or repository `open-vm-tools` first. If unavailable, builds the bundled ARM recipe. Enables the system `vmtoolsd` and user `vmware-autofit` services. The KMS plugin defaults to enabled in the bundled version; no shared-folder, clipboard or drag-and-drop setup is needed. `autofit.py` reads Fusion's mode 0 and suggested X/Y per connected `Virtual-N` from `vmwgfxctrl`, not Hyprland's sometimes stale mode cache. It applies 60 Hz modes using `hl.monitor`, keeps each scale, rounds down to integral logical dimensions, and closes gaps between adjacent screens. It listens for DRM hotplug and Hyprland monitor/reload events without polling. It does not edit saved panel settings. Intended for extended, unrotated outputs, not custom mirrored layouts.
- **Audio:** Select VMware's **HD Audio Controller Analog Stereo** output first. This briefly restarts WirePlumber when a change is needed. The rule matches the detected 16-bit VMware playback sink, not the mic or every sound card. `S16LE` doubled the observed hardware buffer from 8,192 to 16,384 frames while retaining the VMware preset's 8,192 frames of headroom. No global rate/quantum change.

### Accelerated Wayland clients

If the probe succeeds, **skip the patch**. If the shell failed, check the logs first:

```sh
journalctl --user -b -t omarchy-shell -n 40
rg -i 'failed to close dmabuf|commence\(' "$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/hyprland.log"
```

On the affected stack, VMware `vmwgfx` can return a surface handle that `GEM_CLOSE` cannot release. Stock Hyprland rejects the buffer and the client fails with `invalid arguments for wl_surface…attach`. [The fix](packages/hyprland/vmwgfx-surface-unref.patch) tries `DRM_VMW_UNREF_SURFACE` **only** after normal close fails on `vmwgfx`. It still rejects a failed release. See [Hyprland discussion #12966](https://github.com/hyprwm/Hyprland/discussions/12966).

```sh
./vm-fixes graphics      # only for the confirmed failure on the matching build
./vm-fixes unrescue      # only if you used rescue, after a successful install
```

The installer requires stock Omarchy `hyprland 0.57.2-36` and `aquamarine 0.16.0-2.5`. It verifies the stock package hash and installed executable, saves the stock package and signature, and builds `0.57.2-36.1` with Omarchy's other patches intact. It installs only Hyprland, not `hyprpm`. A build takes several minutes. **Save work, log out and log back in.** A shell restart or `hyprctl reload` does not replace the compositor. Don't restart the shell between removing rescue and logging out.

If versions differ or the original package is unavailable, **do not downgrade, bypass checksums or pin Hyprland**. Keep rescue if necessary. Test the newer build first. If still affected, obtain the matching Omarchy recipe, rebase the small VMware patch, refresh its checksum, and check plugin ABI and rollback availability before changing the installer guards. Omarchy upgrades may replace the local build.

### Browser acceleration

Chromium's Linux GPU blocklist disables hardware compositing on VMware `SVGA3D` (`0x15ad`), forcing single-threaded CPU compositing (`VizCompositorThread`) that bottlenecks high-DPI video playback.

```sh
./vm-fixes browser
```

This appends `--ignore-gpu-blocklist` to existing `~/.config/chrome-flags.conf` and `~/.config/chromium-flags.conf`, preserves custom flags, and refuses symlinks. Fully quit Chrome/Chromium (including any background `--no-startup-window --keep-alive-for-test` process) and relaunch so it picks up the flag. Video decoding stays on CPU (there is no VA-API driver for `vmwgfx`), while compositing and rasterization move to `GaneshGL` on `SVGA3D`.

### Optional Vulkan

`./vm-fixes vulkan` installs Mesa `vulkan-swrast` (Lavapipe) for Vulkan-only clients. It is CPU rendering, not accelerated Vulkan. Fusion's virtual SVGA3D OpenGL path is separate. Do not install Apple GPU drivers to drive a VMware adapter.

## Verify after login

```sh
./vm-fixes check probe
hyprctl configerrors
hyprctl plugin list
```

Expect `desktopReady` to return `true`, no old compositor warning, and SVGA3D from the client. After fully restarting Chrome/Chromium, open `chrome://gpu` and confirm `Compositing: Hardware accelerated` and `Skia Backend: GaneshGL` on `SVGA3D`. Resize the window and toggle multi-monitor fullscreen. Run `check` again: compare `(width, height, x, y)` for each screen. If the targets don't change, inspect `vmwgfxctrl --print-topology` and `systemctl status vmtoolsd`. If the targets change but Hyprland doesn't, check `journalctl --user -b -u vmware-autofit` and the session environment. Play audio and watch `pw-top`: the sink should use S16LE and its **ERR count should stop increasing**. Confirm by listening.

## Recovery and removal

The installer refuses to replace different user files or symlinks. If it stops, compare files and move aside only those you intend to replace. Commands run in order and stop on failure; completed steps are not automatically undone. Run in a visible terminal for sudo prompts. Without a TTY it uses Omarchy's polkit dialog and noninteractive pacman. Review the scripts and PKGBUILDs before authorizing them.

If a login fails, use a TTY. For the original matching stack only:

```sh
./vm-fixes rescue
sudo pacman -U "$HOME/.local/state/omarchy-vm-fixes/rollback/hyprland-0.57.2-36-aarch64.pkg.tar.zst"
```

Log out and back in. `unrescue` removes only matching rescue files. To undo individual user fixes, remove **only** the files you installed:

```sh
systemctl --user disable --now vmware-autofit.service
rm ~/.config/systemd/user/vmware-autofit.service ~/.local/bin/omarchy-vmware-autofit
systemctl --user daemon-reload
hyprctl reload
hyprctl configerrors

rm ~/.config/wireplumber/wireplumber.conf.d/90-vmware-playback.conf
systemctl --user restart wireplumber.service
```

To undo the browser flag override, remove `--ignore-gpu-blocklist` from `~/.config/chrome-flags.conf` and `~/.config/chromium-flags.conf`, then fully restart Chrome/Chromium.

If previously absent and no longer wanted, disable `vmtoolsd` with `sudo systemctl disable --now vmtoolsd.service` and review removal of `open-vm-tools` or `vulkan-swrast` with `omarchy pkg drop`. Don't remove a provider required by another package.

## Sources and tests

- [Omarchy recipe](https://github.com/omacom/omarchy-pkgs/tree/8dcc550373cd6ec3582a39218c200029d404ed72/pkgbuilds/hyprland): Omarchy release 0.57.2-36 plus the VMware patch, with packaging path checks. The upstream release is 0.57.2, commit `11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947`.
- [Arch VMware Tools recipe](https://gitlab.archlinux.org/archlinux/packaging/packages/open-vm-tools/-/tree/f5855963a6a9d313b890dbdc904c1f87255f0e7a): 13.1.10, ARM enabled, GTK3 and resolutionKMS selected, optional Doxygen dependency omitted. Upstream notices are included in `packages/`.
- `python3 -m unittest discover -s tests -v` runs offline with a temporary home and mocked service/package commands. For source verification and patch application without installation, copy either recipe directory to a temporary directory and run `makepkg -od` there as a normal user. This does not compile or install the package.
