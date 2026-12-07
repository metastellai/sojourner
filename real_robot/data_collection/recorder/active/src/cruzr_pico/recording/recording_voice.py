"""Route recorder acknowledgments to the robot's built-in speaker."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


CUES = {
    'capture_start_requested': 'start',
    'capture_start_rejected': 'rejected',
    'capture_stopping': 'stop',
}
PLAYER_PATH = '/home/walker/cruzr_recording_voice/recording_voice.py'
ORIN_AUDIO = 'alsa_output.platform-sound.analog-stereo'


def stop(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=.3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def open_player():
    return subprocess.Popen([
        '/usr/bin/ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4',
        '-o', 'ServerAliveInterval=4', '-o', 'ServerAliveCountMax=2',
        'walker@192.168.11.3', '/usr/bin/python3', '-u', PLAYER_PATH, 'play',
    ], stdin=subprocess.PIPE, bufsize=0)


def relay():
    journal = subprocess.Popen([
        '/usr/bin/journalctl', '--user', '--unit=cruzr-pico-recorder.service',
        '--follow', '--lines=0', '--output=cat', '--no-pager',
    ], stdout=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
    player = None
    try:
        player = open_player()
        for line in journal.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            cue = CUES.get(event.get('event'))
            if cue is None:
                continue
            if player.poll() is not None:
                player.stdin.close()
                player = open_player()
            request = (cue + '\n').encode('ascii')
            try:
                player.stdin.write(request)
            except BrokenPipeError:
                stop(player)
                player.stdin.close()
                player = open_player()
                player.stdin.write(request)
    finally:
        if player is not None:
            stop(player)
        stop(journal)


def audio_command(cue):
    wave = Path(__file__).with_name(cue + '.wav')
    return ['/usr/bin/paplay', '--device=' + ORIN_AUDIO, '--client-name=CRUZR recording voice',
            '--stream-name=Recording acknowledgment', '--latency-msec=60', str(wave)]


def play():
    for cue in CUES.values():
        if not Path(__file__).with_name(cue + '.wav').is_file():
            raise FileNotFoundError('Missing recording voice asset: ' + cue)
    print('Robot recording voice ready on ' + ORIN_AUDIO, flush=True)
    player = None
    try:
        for line in sys.stdin:
            cue = line.strip()
            if cue not in CUES.values():
                continue
            stop(player)
            player = subprocess.Popen(audio_command(cue), stdin=subprocess.DEVNULL)
    finally:
        stop(player)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('relay', 'play', 'test'))
    mode = parser.parse_args().mode
    if mode == 'relay':
        relay()
    elif mode == 'play':
        play()
    else:
        subprocess.run(audio_command('test'), stdin=subprocess.DEVNULL, timeout=5, check=True)


if __name__ == '__main__':
    main()
