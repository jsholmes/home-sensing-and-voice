PYTHON ?= python3.12
.PHONY: setup test demo-voice
setup:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --require-hashes -r requirements.lock
test:
	.venv/bin/python -m unittest discover -s apps/voice -v
demo-voice:
	.venv/bin/python apps/voice/demo.py
