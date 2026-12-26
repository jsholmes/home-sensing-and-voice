# Local speech check for follow-ups

This optional check only runs on a paired, authenticated rolling follow-up. Home Assistant still controls the four-second speech-start window and playback suppression. After a possible start, the bridge examines incoming 16 kHz microphone audio with [Silero VAD 6.2.1](https://github.com/snakers4/silero-vad/tree/v6.2.1). The speech check runs on the CPU. It does not transcribe, recognize a speaker, or contact a provider.

A positive 32 ms frame (score at least 0.5) or three adjacent weaker frames (at least 0.25 each) release all buffered audio in order and allow the rest to stream. If the window ends without a match and the peak is below 4096 on the signed 16-bit scale, a second pass increases the detector volume by at most 32 times. The original audio stays unchanged. These are adjustable design choices in the code. Loud background sounds may still pass. Quiet, clipped or distant words may be missed. Keep a physical test with short answers in the target room.

* With no speech evidence, the bridge completes the authenticated exchange with an empty reply and no continuation. It makes no provider request, consumes no hourly request slot and saves no audio or transcript. The timing log records `no_speech` and `ignored_followup`.
* Speech evidence starts normal processing including the existing relevance check. `speech_detected` records the local decision. If inference fails during a turn, `speech_check_failed` records the fallback to the existing relevance check. No decision depends on transcript availability.
* A missing or incorrect model fails startup when the feature is configured. Verify it on a separate test process before switching. A wake or legacy adapter keeps its existing behavior.

## Reproduce the optional runtime

Use CPython 3.12 on Linux x86-64. Run the following from `apps/voice` in a fresh, protected staging area with `STAGE` set to an absolute path outside the checkout. The Linux lock is specific to that platform. Keep dependency downloads out of the bridge process. The model wheel provides only the checked weights and license. No PyTorch install is needed.

```sh
set -eu
umask 077
python3.12 -m venv "$STAGE/env"
"$STAGE/env/bin/python" -m pip install --only-binary=:all: --require-hashes -r followup-speech-linux.lock
"$STAGE/env/bin/python" -m pip check
"$STAGE/env/bin/python" -m pip download --no-deps --only-binary=:all: -d "$STAGE" silero-vad==6.2.1
"$STAGE/env/bin/python" - "$STAGE" <<'PY'
from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile
import io, sys
from followup_speech import load_detector

p = Path(sys.argv[1])
wheel = (p / "silero_vad-6.2.1-py3-none-any.whl").read_bytes()
if sha256(wheel).hexdigest() != "09de93c4d874bb19c53e62a47dd38be5f163cedad2b5599583231f2a84ef79cb":
    raise ValueError("Wrong model package")
with ZipFile(io.BytesIO(wheel)) as package:
    (p / "vad.onnx").write_bytes(package.read("silero_vad/data/silero_vad.onnx"))
    (p / "LICENSE.Silero").write_bytes(package.read("silero_vad-6.2.1.dist-info/licenses/LICENSE"))
gate = load_detector(p / "vad.onnx")()
if gate.feed(bytes(32000)) or gate.finish() or gate.failed:
    raise ValueError("Silent sample failed")
PY
```

Install the runtime and model read-only for the service account. Add the isolated environment's `lib/python3.12/site-packages` to the bridge service's `PYTHONPATH` only, or install the pinned dependencies in its own private environment. Set `followup_vad_model` to the absolute, non-symlink path to `vad.onnx` in the paired bridge profile. Keep the required settings in [rolling follow-ups](PAIRED_TOOLS.md). Restart the bridge while idle and verify its version, microphone channel and a genuine follow-up.

Run `make test` at repository root for the offline stream, privacy and protocol tests with doubles. Exercise the real detector separately with synthetic short and quiet words, non-speech, and a spoken follow-up. Avoid sending historical audio into the live pipeline. To roll back, remove `followup_vad_model` and the optional runtime path, then restart the idle bridge. No Home Assistant update is needed for an existing rolling installation.
