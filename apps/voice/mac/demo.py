"""Synthetic source for local development."""
import json
import time

now = time.time()
print(json.dumps({
    "Demo Studio": {"t": now, "v": 71},
    "Demo Loft": {"t": now, "v": None},
    "Demo Den": {"t": now - 650, "v": 61},
}))
