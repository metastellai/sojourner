"""Factory UtarsRecorder/UtarsPlayer nine-value grip frames. Pure codec, no publisher.

The installed recorder was exercised with distinct synthetic values in private
network/IPC/PID/device namespaces. Never interpret the last two policy dimensions
as radians or invent force/current/velocity settings from a model's position output.
"""
import math

FIELDS = ('init', 'mode', 'stop', 'reset', 'homing', 'pos', 'vel', 'force', 'cur')
FLAGS = FIELDS[:5]


def decode_frame(values):
    if len(values) != len(FIELDS) or any(isinstance(v, bool) or not isinstance(v, (int, float))
                                        or not math.isfinite(v) for v in values):
        raise ValueError('Factory grip frame requires nine finite numeric values')
    command = dict(zip(FIELDS, values))
    for name in FLAGS:
        if not 0 <= command[name] <= 65535 or command[name] != int(command[name]):
            raise ValueError('Factory uint16 grip command field: '+name)
        command[name] = int(command[name])
    return command


def encode_frame(command):
    if set(command) != set(FIELDS):
        raise ValueError('Complete native grip command profile required; no guessed defaults')
    checked = decode_frame([command[n] for n in FIELDS])
    return [checked[n] for n in FIELDS]


def position_command(position_m, published_command):
    """Prepare a position from an explicit existing command profile; does not grant execution."""
    original = decode_frame(encode_frame(published_command))
    if original['mode'] != 0 or any(original[n] != 0 for n in ('init', 'stop', 'reset', 'homing')):
        raise ValueError('Native replay must not initialize, home, reset, stop or change gripper mode')
    # PGC-140-50: vel is percent (0 means firmware default), force is N.
    if (not 0 <= original['vel'] <= 100 or not 0 <= original['force'] <= 100
            or original['cur'] < 0):
        raise ValueError('Invalid PGC-140-50 profile: vel 0–100 percent, force 0–100 N')
    if isinstance(position_m, bool) or not isinstance(position_m, (int, float)) or not math.isfinite(position_m) or not 0 <= position_m <= .05:
        raise ValueError('Gripper position must be metres in the verified 0–0.05 range')
    return encode_frame({**original, 'pos': float(position_m)})
