#!/usr/bin/python3
"""Fit Hyprland's virtual outputs to VMware Fusion's DRM topology."""

import json
import os
import re
import select
import socket
import subprocess
import time
from fractions import Fraction


def layout(topology, monitors):
    """Map active Virtual-N outputs to (pixel width, height, logical x, y)."""
    # Probe the driver, not Hyprland's cached list. Mode 0 is Fusion's request.
    host = {}
    sizes = {}
    for block in topology.split('Connector: ')[1:]:
        output = re.match(r'(Virtual-\d+) \(DRM_MODE_CONNECTED\)', block)
        if not output or output[1] not in monitors:
            continue
        name = output[1]
        mode = re.search(r'^\s*0: "(\d+)x(\d+)"', block, re.MULTILINE)
        offsets = dict(
            re.findall(
                r'suggested ([XY])\s+(?:(?!suggested |Modes:).)*?con_value\s*:\s*(\d+)',
                block,
                re.DOTALL,
            )
        )
        if not mode or len(offsets) != 2:
            continue
        # Keep logical dimensions integral or Hyprland may reset the user's scale.
        step = Fraction(monitors[name]['scale']).limit_denominator(120).numerator
        w, h = map(int, mode.groups())
        if min(w, h) < step:
            continue
        sizes[name] = (w // step * step, h // step * step)
        host[name] = (int(offsets['X']), int(offsets['Y']), w, h)

    # Fusion positions are pixels. Hyprland uses logical coordinates, and
    # macOS can leave a gap (e.g. the menu bar) between adjacent screens.
    positions = {name: [0, 0] for name in host}
    for axis in (0, 1):
        cross = 1 - axis
        for name, rect in sorted(host.items(), key=lambda item: item[1][axis]):
            pos = round(rect[axis] / monitors[name]['scale'])
            nearest = -1
            for other, prev in host.items():
                end = prev[axis] + prev[axis + 2]
                if (
                    nearest < end <= rect[axis]
                    and prev[cross] < rect[cross] + rect[cross + 2]
                    and rect[cross] < prev[cross] + prev[cross + 2]
                ):
                    # Join the nearest screen to the left or above.
                    nearest = end
                    pos = positions[other][axis] + round(
                        sizes[other][axis] / monitors[other]['scale']
                    )
            positions[name][axis] = pos
    return {name: (*sizes[name], *positions[name]) for name in host}


def plan():
    topology = subprocess.check_output(['vmwgfxctrl', '--print-topology'], text=True)
    screens = json.loads(subprocess.check_output(['hyprctl', '-j', 'monitors']))
    monitors = {m['name']: m for m in screens if m['mirrorOf'] == 'none'}
    return monitors, layout(topology, monitors)


def _rect(m, w=None, h=None, x=None, y=None):
    scale = m['scale']
    lw = round((m['width'] if w is None else w) / scale)
    lh = round((m['height'] if h is None else h) / scale)
    if m.get('transform', 0) % 2 == 1:
        lw, lh = lh, lw
    return (m['x'] if x is None else x, m['y'] if y is None else y, lw, lh)


def _overlaps(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _order_moves(monitors, targets):
    """Order monitor updates so no intermediate state introduces an overlap."""
    state = {name: _rect(m) for name, m in monitors.items()}
    dst = {name: _rect(monitors[name], *target) for name, target in targets.items()}
    pending = [
        name
        for name, target in targets.items()
        if target
        != (
            monitors[name]['width'],
            monitors[name]['height'],
            monitors[name]['x'],
            monitors[name]['y'],
        )
    ]
    staged = set()
    moves = []
    while pending:
        for name in pending:
            if not any(_overlaps(dst[name], other) for k, other in state.items() if k != name):
                moves.append((name, *targets[name]))
                state[name] = dst[name]
                pending.remove(name)
                break
        else:
            candidate = next((name for name in pending if name not in staged), None)
            if candidate is None:
                for name in pending:
                    moves.append((name, *targets[name]))
                break
            stage_x = max(r[0] + r[2] for r in (*state.values(), *dst.values()))
            w, h = targets[candidate][:2]
            moves.append((candidate, w, h, stage_x, 0))
            state[candidate] = _rect(monitors[candidate], w, h, stage_x, 0)
            staged.add(candidate)
    return moves


def fit():
    monitors, targets = plan()
    moves = _order_moves(monitors, targets)
    if not moves:
        return
    for name, (w, h, x, y) in targets.items():
        m = monitors[name]
        if (w, h, x, y) != (m['width'], m['height'], m['x'], m['y']):
            print(f'{name}: {w}x{h} at {float(m["scale"]):g}x, position {x}x{y}', flush=True)
    rules = [
        f'hl.monitor({{output="{name}", mode="{w}x{h}@60", '
        f'position="{x}x{y}", scale={float(monitors[name]["scale"]):g}}})'
        for name, w, h, x, y in moves
    ]
    subprocess.run(['hyprctl', 'eval', '; '.join(rules)], check=True)


def watch(drm, hypr):
    # Allow a burst of hotplug events to settle. Unrelated Hyprland events
    # must not postpone a fit indefinitely (e.g. while moving the pointer).
    deadline = time.monotonic() + 0.2
    partial = b''
    while True:
        delay = None if deadline is None else max(0, deadline - time.monotonic())
        if delay == 0:
            fit()
            deadline = None
            continue
        ready, _, _ = select.select([drm, hypr], [], [], delay)
        if drm in ready:
            event, sender = drm.recvfrom(16384)
            if sender[0] == 0 and b'\0SUBSYSTEM=drm\0' in event:
                deadline = time.monotonic() + 0.2
        if hypr in ready:
            data = hypr.recv(16384)
            if not data:
                return
            *events, partial = (partial + data).split(b'\n')
            if any(
                line.startswith((b'configreloaded>>', b'monitoradded', b'monitorremoved'))
                for line in events
            ):
                deadline = time.monotonic() + 0.2


if __name__ == '__main__':
    runtime = os.environ['XDG_RUNTIME_DIR']
    instance = os.environ['HYPRLAND_INSTANCE_SIGNATURE']
    with (
        socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 15) as drm,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as hypr,
    ):
        drm.bind((0, 1))  # NETLINK_KOBJECT_UEVENT
        hypr.connect(f'{runtime}/hypr/{instance}/.socket2.sock')
        watch(drm, hypr)
