"""Companion's audio-only signaling adapter. No images or physical camera.

The native app offers one send-only audio track via the camera WebRTC API.
The peer is the owner's open intercom panel on that same phone. Only the panel
can answer, and the client verifies the native session id before taking samples.
"""

import asyncio
import secrets

from homeassistant.components.camera import (
    Camera,
    CameraEntityFeature,
    WebRTCAnswer,
    WebRTCCandidate,
    WebRTCError,
)
from homeassistant.core import callback
from webrtc_models import RTCIceCandidateInit

from . import MIC_KEY


def audio_only(sdp, direction):
    if not isinstance(sdp, str) or len(sdp) > 32768:
        return False
    lines = sdp.splitlines()
    media = [line for line in lines if line.startswith("m=")]
    return (
        len(media) == 1
        and media[0].startswith("m=audio ")
        and [
            l
            for l in lines
            if l in {"a=sendonly", "a=recvonly", "a=sendrecv", "a=inactive"}
        ]
        == ["a=" + direction]
    )


class PhoneInput(Camera):
    """A hidden signaling endpoint for one phone-originated audio track."""

    _attr_name = "Intercom phone audio"
    _attr_entity_registry_visible_default = False
    _attr_icon = "mdi:microphone-outline"
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, entry):
        super().__init__()
        self._attr_unique_id = entry.entry_id + "-intercom-phone"
        self.owner = None
        self.expires = None
        self.reset()

    @callback
    def reset(self):
        if self.expires:
            self.expires.cancel()
        self.expires = self.owner = self.ticket = self.session = self.send = (
            self.offer
        ) = None
        self.answered = False
        self.ice = []

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.hass.data[MIC_KEY] = self

    async def async_will_remove_from_hass(self):
        self.reset()
        if self.hass.data.get(MIC_KEY) is self:
            self.hass.data.pop(MIC_KEY)
        await super().async_will_remove_from_hass()

    async def async_camera_image(self, width=None, height=None):
        return None

    async def async_handle_async_webrtc_offer(
        self, offer_sdp, session_id, send_message
    ):
        if not self.ticket or self.session or not audio_only(offer_sdp, "sendonly"):
            send_message(WebRTCError("unavailable", "Start a call from Intercom first"))
            return
        self.session = session_id
        self.send = send_message
        self.offer = offer_sdp

    async def async_on_webrtc_candidate(self, session_id, candidate):
        if (
            self.ticket
            and session_id == self.session
            and len(self.ice) < 48
            and " typ host" in candidate.candidate
            and len(candidate.candidate) < 2048
        ):
            self.ice.append(candidate.to_dict())

    @callback
    def close_webrtc_session(self, session_id):
        if self.session == session_id:
            self.reset()

    def signal(self, owner, data):
        op = data.get("op")
        if op == "mic_open":
            if self.ticket or not self.entity_id:
                raise ValueError("busy")
            self.owner = owner
            self.ticket = secrets.token_hex(24)
            self.expires = asyncio.get_running_loop().call_later(32, self.reset)
            return {"ticket": self.ticket, "entity": self.entity_id}
        if not self.ticket or self.owner != owner or self.ticket != data.get("ticket"):
            raise ValueError("expired")
        if op == "mic_stop":
            self.reset()
            return {}
        if op == "mic_signal":
            offset = data.get("offset", 0)
            if type(offset) is not int or not 0 <= offset <= len(self.ice):
                raise ValueError("offset")
            return {
                "session": self.session,
                "offer": self.offer if not self.answered else None,
                "candidates": self.ice[offset:],
            }
        if not self.send or data.get("session") != self.session:
            raise ValueError("session")
        if (
            op == "mic_answer"
            and not self.answered
            and audio_only(data.get("answer"), "recvonly")
        ):
            self.answered = True
            self.offer = None
            self.send(WebRTCAnswer(data["answer"]))
            return {}
        if op == "mic_ice" and self.answered:
            item = data["candidate"]
            if (
                isinstance(item, dict)
                and isinstance(item.get("candidate"), str)
                and " typ host" in item["candidate"]
                and len(item["candidate"]) < 2048
                and item.get("sdpMLineIndex", 0) == 0
            ):
                self.send(
                    WebRTCCandidate(
                        RTCIceCandidateInit(
                            item["candidate"],
                            sdp_mid=item.get("sdpMid"),
                            sdp_m_line_index=0,
                        )
                    )
                )
                return {}
        raise ValueError("signal")


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([PhoneInput(entry)])
