"""Optional local audio test. Run only with a trusted installed Saturn 2 binary."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from platform import platform

import numpy as np
import pedalboard as pb

from saturn_preset import SATURN_CID


def validate(binary, preset):
    data = preset.read_bytes()
    if data[:40] != b'VST3\x01\0\0\0' + SATURN_CID:
        raise ValueError('Expected a Saturn 2 VST3 preset')
    signal = np.random.default_rng(4).normal(0, 0.1, (2, 96000)).astype('float32')
    renders, readbacks = [], []
    for load in (False, True, True, False):
        plugin = pb.load_plugin(str(binary.resolve()))
        if plugin.preset_data[:40] != data[:40]:
            raise ValueError('VST3 class mismatch')
        if load:
            plugin.load_preset(str(preset.resolve()))
        audio = plugin(signal.copy(), 48000, buffer_size=512)
        if not np.isfinite(audio).all():
            raise ValueError('Non-finite output')
        renders.append(audio)
        readbacks.append(plugin.preset_data == data)
    return {
        'platform': platform(), 'host': 'pedalboard ' + pb.__version__, 'plugin': plugin.name,
        'binary': str(binary), 'preset': str(preset), 'sha256': sha256(data).hexdigest(),
        'input': 'numpy default_rng(4) normal(0,0.1) float32 stereo, 96000 frames, 48000 Hz, block 512',
        'render_order': ['default', 'converted', 'converted', 'default'], 'exact_preset_readbacks': readbacks,
        'output_rms': [float(np.sqrt(np.mean(y**2))) for y in renders],
        'max_conversion_delta': float(np.max(np.abs(renders[0] - renders[1]))),
        'max_repeat_delta': float(np.max(np.abs(renders[1] - renders[2]))),
        'fl_studio_validation': 'not run', 'original_clap_audio_comparison': 'not run',
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    parser.add_argument('preset', type=Path)
    args = parser.parse_args()
    report = validate(args.binary, args.preset)
    print(json.dumps(report, indent=2))
    if not all(report['exact_preset_readbacks'][1:3]):
        raise SystemExit('Saturn did not return the exact converted preset')
