PYTHON ?= python3.12
.PHONY: voice-release-check
.PHONY: demo-calibration-ui check-calibration-ui demo-calibration demo-behavior evaluate-behavior check-behavior setup test demo evaluate demo-voice demo-sensing replay-voice bench-voice demo-zones demo-cameras check-cameras
setup:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --require-hashes -r requirements.lock
test:
	.venv/bin/python -m unittest discover -s apps/voice -v
	.venv/bin/python -m unittest discover -s apps/sensing -v
voice-release-check:
	@.venv/bin/python -I -B apps/voice/release_check.py
demo-voice:
	.venv/bin/python apps/voice/demo.py
replay-voice:
	@.venv/bin/python apps/voice/benchmark.py replay apps/voice/fixtures/synthetic-trace.jsonl
bench-voice:
	@mkdir -p artifacts
	@.venv/bin/python apps/voice/benchmark.py loopback artifacts/loopback.jsonl --bridge "$$(git describe --always --dirty)"
demo-sensing:
	.venv/bin/python -m apps.sensing.demo
demo-cameras:
	.venv/bin/python -m apps.sensing.cameras
check-cameras:
	@.venv/bin/python -m apps.sensing.cameras --check
demo-zones:
	.venv/bin/python -m apps.sensing.doorway
demo: demo-voice demo-sensing demo-zones
	.venv/bin/python apps/voice/demo_recall.py
	.venv/bin/python apps/voice/arbitration.py
	.venv/bin/python apps/voice/speaker.py
	.venv/bin/python apps/voice/events.py
evaluate: replay-voice
	.venv/bin/python apps/voice/comparison.py
demo-behavior:
	@.venv/bin/python -m apps.sensing.behavior demo
evaluate-behavior:
	@.venv/bin/python -m apps.sensing.behavior evaluate
check-behavior: demo-behavior check-calibration-ui
	node apps/sensing/behavior/browser.cjs artifacts/behavior.html
demo-calibration:
	@.venv/bin/python -m apps.sensing.behavior.learned_demo
demo-calibration-ui:
	@.venv/bin/python -m apps.sensing.behavior learned
check-calibration-ui: demo-calibration-ui
	node apps/sensing/behavior/browser.cjs artifacts/calibration.html learned
