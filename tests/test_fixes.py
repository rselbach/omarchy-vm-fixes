"""Offline checks: never start a service, install a package or change the desktop."""

import contextlib
import io
import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import autofit

ROOT = Path(__file__).resolve().parents[1]


def connector(number, width, height, x=0, y=0):
    return f'''Connector: Virtual-{number} (DRM_MODE_CONNECTED)
    5: suggested X  (id=35, flags=6, count_values=2)
        values       : 0 4294967295
        con_value    : {x}
    6: suggested Y  (id=36, flags=6, count_values=2)
        con_value    : {y}
    Modes:
      0: "{width}x{height}" {width}x{height} 60
      1: "4096x2160" 4096x2160 60
'''


class LayoutTests(unittest.TestCase):
    def test_fullscreen_with_menu_bar_gap(self):
        topology = (
            connector(2, 1728, 1084, 192, 1113)
            + connector(3, 1920, 1080, 1920)
            + connector(1, 1920, 1080)
        )
        monitors = {f'Virtual-{n}': {'scale': 2} for n in (1, 2, 3)}
        self.assertEqual(
            autofit.layout(topology, monitors),
            {
                'Virtual-1': (1920, 1080, 0, 0),
                'Virtual-2': (1728, 1084, 96, 540),
                'Virtual-3': (1920, 1080, 960, 0),
            },
        )

    def test_window_uses_current_scale_and_ignores_disconnected_outputs(self):
        topology = connector(1, 1619, 1013) + 'Connector: Virtual-2 (DRM_MODE_DISCONNECTED)\n'
        for scale, expected in [(2, (1618, 1012)), (1.5, (1617, 1011)), (1, (1619, 1013))]:
            monitors = {'Virtual-1': {'scale': scale}, 'Virtual-2': {'scale': 1}}
            self.assertEqual(autofit.layout(topology, monitors), {'Virtual-1': (*expected, 0, 0)})

    def test_nearest_edge_with_mixed_scales(self):
        topology = ''.join(connector(n, 1920, 1080, (n - 1) * 1920) for n in (3, 2, 1))
        monitors = {f'Virtual-{n}': {'scale': scale} for n, scale in enumerate([2, 1, 2], 1)}
        self.assertEqual(autofit.layout(topology, monitors)['Virtual-3'], (1920, 1080, 2880, 0))

    def test_incomplete_or_already_fitted_output(self):
        screen = {'name': 'Virtual-1', 'width': 1920, 'height': 1080, 'scale': 1, 'x': 0, 'y': 0}
        incomplete = connector(1, 1920, 1080).replace('suggested Y', 'unknown')
        self.assertEqual(autofit.layout(incomplete, {'Virtual-1': screen}), {})
        with (
            patch.object(
                autofit,
                'plan',
                return_value=({'Virtual-1': screen}, {'Virtual-1': (1920, 1080, 0, 0)}),
            ),
            patch('subprocess.run') as run,
        ):
            autofit.fit()
            run.assert_not_called()

    def test_moves_avoid_intermediate_overlap_when_growing_into_auto_layout(self):
        monitors = {
            'Virtual-1': {'name': 'Virtual-1', 'width': 3708, 'height': 2024, 'scale': 2, 'x': 0, 'y': 0},
            'Virtual-2': {'name': 'Virtual-2', 'width': 3456, 'height': 2168, 'scale': 2, 'x': 1854, 'y': 0},
            'Virtual-3': {'name': 'Virtual-3', 'width': 3840, 'height': 2160, 'scale': 2, 'x': 3582, 'y': 0},
        }
        targets = {
            'Virtual-1': (3840, 2160, 0, 0),
            'Virtual-2': (3456, 2168, 192, 1080),
            'Virtual-3': (3840, 2160, 1920, 0),
        }
        moves = autofit._order_moves(monitors, targets)
        state = {k: autofit._rect(v) for k, v in monitors.items()}
        for name, w, h, x, y in moves:
            state[name] = autofit._rect(monitors[name], w, h, x, y)
            rects = list(state.values())
            for i, a in enumerate(rects):
                for b in rects[i + 1 :]:
                    self.assertFalse(autofit._overlaps(a, b), f'overlap after {name}: {state}')
        self.assertEqual(
            {k: (v[0], v[1]) for k, v in state.items()},
            {k: (v[2], v[3]) for k, v in targets.items()},
        )

    def test_moves_stage_swapped_monitors_without_overlap(self):
        monitors = {
            'Virtual-1': {'name': 'Virtual-1', 'width': 3840, 'height': 2160, 'scale': 2, 'x': 0, 'y': 0},
            'Virtual-2': {'name': 'Virtual-2', 'width': 3456, 'height': 2168, 'scale': 2, 'x': 1920, 'y': 0},
            'Virtual-3': {'name': 'Virtual-3', 'width': 3840, 'height': 2160, 'scale': 2, 'x': 192, 'y': 1084},
        }
        targets = {
            'Virtual-1': (3840, 2160, 0, 0),
            'Virtual-2': (3456, 2168, 192, 1080),
            'Virtual-3': (3840, 2160, 1920, 0),
        }
        moves = autofit._order_moves(monitors, targets)
        state = {k: autofit._rect(v) for k, v in monitors.items()}
        for name, w, h, x, y in moves:
            state[name] = autofit._rect(monitors[name], w, h, x, y)
            rects = list(state.values())
            for i, a in enumerate(rects):
                for b in rects[i + 1 :]:
                    self.assertFalse(autofit._overlaps(a, b), f'overlap after {name}: {state}')
        self.assertEqual(
            {k: (v[0], v[1]) for k, v in state.items()},
            {k: (v[2], v[3]) for k, v in targets.items()},
        )


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, {'HOME': str(self.home), 'HYPRLAND_INSTANCE_SIGNATURE': ''})
        )
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.run = self.enterContext(patch('subprocess.run'))
        self.output = self.enterContext(patch('subprocess.check_output'))
        self.actions = runpy.run_path(str(ROOT / 'vm-fixes'))

    def test_rescue_is_reversible_and_refuses_modified_files(self):
        self.actions['rescue']()
        self.actions['rescue']()
        shim = self.home / '.local/bin/quickshell'
        self.assertTrue(os.access(shim, os.X_OK))
        override = self.home / '.config/systemd/user/owed.service.d/vmware.conf'
        original = override.read_bytes()
        override.write_text('custom')
        with self.assertRaises(SystemExit):
            self.actions['unrescue']()
        self.assertTrue(shim.exists())
        override.write_bytes(original)
        self.actions['unrescue']()
        self.assertFalse(shim.exists() or override.exists())

    def test_refuse_symlinks(self):
        path = self.home / 'linked'
        path.symlink_to(self.home / 'missing')
        with self.assertRaises(SystemExit):
            self.actions['install'](path, b'content')
        self.assertFalse(path.exists())

    def test_display_does_not_replace_custom_helper(self):
        helper = self.home / '.local/bin/omarchy-vmware-autofit'
        helper.parent.mkdir(parents=True)
        helper.write_text('custom')
        with self.assertRaises(SystemExit):
            self.actions['display']()
        self.run.assert_not_called()
        self.assertEqual(helper.read_text(), 'custom')

    def test_display_uses_existing_vmware_tools(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, 'open-vm-tools 6:13.1.10-2')
        with (
            patch('shutil.which', return_value='/usr/bin/vmwgfxctrl'),
            patch.object(Path, 'is_file', return_value=True),
        ):
            self.actions['display']()
            self.actions['display']()
        helper = self.home / '.local/bin/omarchy-vmware-autofit'
        self.assertTrue(os.access(helper, os.X_OK))
        self.assertEqual(helper.read_bytes(), (ROOT / 'autofit.py').read_bytes())
        self.run.assert_called_with(
            ('systemctl', '--user', 'enable', '--now', 'vmware-autofit.service'), check=True
        )
        self.assertFalse(any(c.args[0][0] in ('sudo', 'pkexec') for c in self.run.call_args_list))

    def test_audio_targets_only_vmware_output(self):
        self.output.return_value = 'node.name = "bluez_output.headset"'
        with self.assertRaises(SystemExit):
            self.actions['audio']()
        self.output.return_value = '''* node.name = "alsa_output.pci-0000_01_01.0.analog-stereo"
          alsa.components = "HDA:15ad1975,15ad1975,00100103"
          alsa.resolution_bits = "16"'''
        self.actions['audio']()
        self.output.return_value += '\n audio.format = "S16LE"'
        self.actions['audio']()
        conf = next(self.home.rglob('90-vmware-playback.conf')).read_text()
        self.assertIn('alsa_output.pci-0000_01_01.0.analog-stereo', conf)
        self.assertIn('audio.format = "S16LE"', conf)
        self.run.assert_called_once_with(
            ('systemctl', '--user', 'restart', 'wireplumber.service'), check=True
        )

    def test_no_downgrade_or_abi_mismatch(self):
        for current, aq in [('0.58.0-1', '0.16.0-1.4'), ('0.57.2-12.1', '0.17.0-1')]:
            self.run.reset_mock()
            self.run.side_effect = [
                subprocess.CompletedProcess([], 0, f'hyprland {current}'),
                subprocess.CompletedProcess([], 0, f'aquamarine {aq}'),
            ]
            with self.assertRaisesRegex(SystemExit, 'Do not downgrade'):
                self.actions['graphics']()
            self.assertTrue(
                all(call.args[0][:2] == ['pacman', '-Q'] for call in self.run.call_args_list)
            )

    def test_probe_requires_hardware_and_rendered_frames(self):
        for log in ('llvmpipe\nPresented frames: 60', 'SVGA3D\nPresented frames: 0', 'SVGA3D'):
            self.run.return_value = subprocess.CompletedProcess([], 0, log)
            with self.assertRaises(SystemExit):
                self.actions['probe']()
        self.run.return_value = subprocess.CompletedProcess([], 0, 'SVGA3D\nPresented frames: 55')
        self.actions['probe']()

    def test_browser_appends_flag_idempotently_and_preserves_custom_flags(self):
        chrome = self.home / '.config/chrome-flags.conf'
        chromium = self.home / '.config/chromium-flags.conf'
        chrome.parent.mkdir(parents=True)
        chrome.write_text('# --ignore-gpu-blocklist\n--ozone-platform=wayland')
        chromium.write_text('--ozone-platform=wayland\n')
        with patch.dict(self.actions['browser'].__globals__, {'vmwgfx_active': lambda: True}):
            self.actions['browser']()
            self.actions['browser']()
        for path in (chrome, chromium):
            text = path.read_text()
            self.assertTrue(text.endswith('--ignore-gpu-blocklist\n'))
            active = [
                line for line in text.splitlines() if not line.startswith('#')
            ]
            self.assertIn('--ozone-platform=wayland', active)
            self.assertEqual(
                sum('--ignore-gpu-blocklist' in line.split() for line in active), 1
            )
        self.assertIn('# --ignore-gpu-blocklist', chrome.read_text().splitlines())

    def test_browser_guards_vmwgfx_symlinks_and_missing_files(self):
        chrome = self.home / '.config/chrome-flags.conf'
        chromium = self.home / '.config/chromium-flags.conf'
        globs = self.actions['browser'].__globals__
        with patch.dict(globs, {'vmwgfx_active': lambda: False}):
            with self.assertRaises(SystemExit):
                self.actions['browser']()
        with patch.dict(globs, {'vmwgfx_active': lambda: True}):
            with self.assertRaises(SystemExit):
                self.actions['browser']()
            chrome.parent.mkdir(parents=True)
            chrome.write_text('--ozone-platform=wayland\n')
            chromium.symlink_to(self.home / 'missing')
            with self.assertRaises(SystemExit):
                self.actions['browser']()
            self.assertEqual(chrome.read_text(), '--ozone-platform=wayland\n')
