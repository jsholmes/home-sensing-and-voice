# Household tools for the paired satellite

For Met.no, the registry entry and its configuration establish the forecast provider. Only an entry tracking the configured home can receive a local area label. The optional adapter policy field `weather_area` accepts a short operator-approved town label and the latitude and longitude of a **public town centre** as decimal degrees. Omit this field unless the coarse label may accompany a forecast in voice context. The label is withheld beyond 10 km, for other providers or when the configuration is incomplete. Coordinates stay in Home Assistant. Treat the forecast as an estimate. See [Home Assistant's Met.no integration](https://www.home-assistant.io/integrations/met/).

For a refused grouped pause or stop, or an uncertain result on those operations, the bridge can use one remaining paired call for a read-only playback check. It uses the original target, discards titles and never repeats the write. The check is limited to 800 ms. A grouped refusal sends no transport command to the speakers. A later status proves only what Home Assistant reported at that time.

This extension to [paired tools](PAIRED_TOOLS.md) gives the realtime model a small vocabulary. The adapter in Home Assistant owns discovery, targeting, actuation and verification. The model gets the requested answer and sends back ordinary words such as room names. Credentials, HA entity IDs, unfiltered attributes, the full Assist prompt and service catalogs stay at the site.

## Try it

| Ask | How it works |
|---|---|
| “Which lights are still on?” then “How about in here?” | Fresh room totals, individual fixture details on a scoped query. |
| “Which rooms have lights on but haven't had any occupancy for 30 minutes?” | Combines current lights with same-room recorder history. A gap or missing baseline is reported separately. Quiet sensors cannot establish that a room is empty. |
| “What changed in the studio in the past hour?” | Select a category such as lights or occupancy. The adapter returns bounded state changes. Ask a clarifying question for ambiguous topics. |
| “How is the house doing?” | Summarizes equipment states, missing data, explicit alerts, connectivity and weather. This is a snapshot, with no continuous anomaly detection. |
| “What would you dim in this room?” | Preview plans return targets and approval requirements with no effects. |
| “Dim the studio lights to 30 percent and turn on the fan.” | Resolve both steps first, apply them once, check each target. Fixed-output lights remain unchanged and appear as skipped. |
| “What’s playing?” or “Set the studio speaker to 20 percent.” | Existing playback tools and new volume, mute and grouping operations use the configured speaker map. |
| “Set a two-minute tea timer.” then “How long is left?” | Uses the paired device's timer API. No delayed commands. |
| “What’s on the shopping list?” | Uses the single exposed shopping list. Adding an item or marking it complete is supported. The tool cannot order anything. |

## Data path

1. The satellite wake word and follow-up speech detection stay local. [Rolling follow-ups](PAIRED_TOOLS.md#optional-voice-and-continuing-conversation) also use a provider relevance check before tool access. The adapter verifies the pipeline, microphone, satellite, frames and mutually authenticated turn socket. An ordinary Wyoming client cannot request a house action.
2. A paired turn carries the clock and any previously approved, fresh temperatures. All other live data is requested on demand. A compact fixed schema replaces full registry uploads. The model can still retain tool results during the bounded session, including shopping items and room labels. Anyone audible to the mic can use enabled capabilities and may hear responses.
3. The bridge exposes `home_status`, `home_history`, `home_control`, `timer`, `shopping` and `music`. The model has at most three tool rounds and the link accepts up to five requests per turn. A write must be a single call. A device plan can express up to six non-overlapping steps. There is one write opportunity per turn. No generic service, template, URL, entity, device ID or approval input exists.
4. The adapter builds an on-demand graph of supported entities. Room aliases are operator-supplied. It rejects unknown or ambiguous targets, disabled entries, mismatched device classes and unavailable controls. Control steps require an explicit room, including `here` or `all`. Keep keypad indicators separate from switches and water equipment separate from ordinary window shades.
5. Before an effect, the adapter validates every step, checks the service and rechecks the resolved plan. The [Home Assistant Assist API](https://developers.home-assistant.io/docs/core/llm/) handles eligible intents only when its own target resolver yields exactly the requested device set. Other supported actions use predefined HA services pinned to the resolved entity IDs. A failure after dispatch blocks retries. The admin LLM API is never exposed.
6. Home Assistant state feedback distinguishes a confirmed change, a partial result, a request sent without confirmation and an unknown outcome. Scene activation proves only that a request was sent. A shade may still be moving. Plans are sequential and cannot guarantee atomic execution. Check state before retrying.

## Authority and independent approval

A paired microphone identifies a device. It cannot authenticate a person. An ordinary room command can directly change lights, fans, window shades, permitted audio controls and small supported comfort settings. Station and catalog playback retain the [paired player rules](PAIRED_TOOLS.md). Only configured standalone speakers accept transport commands. A pending review cannot authorize any other request.

Whole-house plans, groups over 24 targets, scenes, named equipment switches, supported pool controls, speaker regrouping, volume above 50 percent, high-volume unmute and major climate changes require review. For mixed plans the entire request waits. An HA administrator opens **Settings → Devices & services → Jarvis Paired Input → Configure**, checks the proposed targets and values, then checks the box and submits once. Submitting unchecked declines. There is a single two-minute pending request held in memory. A different account, expired request, changed target, consumed form or integration reload cannot approve it. Physical safety interlocks remain essential. Pool covers and identified waste disposals require local control. No security disarming, access grants, administrative changes, purchases, raw camera streams or external messaging are implemented.

## Enable on a compatible installation

Start with the verified [paired setup](PAIRED.md) and [mutual TLS](PAIRED_TOOLS.md). Keep private files out of both the repository and prompts. Back up the two current versions, policy, assistant selection and settings fingerprints.

- Install the complete `home_assistant/custom_components/jarvis_input` directory, including translations. Check configuration before a planned Core restart. This experiment uses version-dependent Python interfaces. Recheck the pairing gate, available intents, Lutron room metadata and recorder after Core updates.
- Set `"native_assist": true` in both the external bridge configuration and the HA adapter policy. The two flags negotiate the model's tool menu. The adapter policy is the local authorization boundary. Remove its flag and reload to revoke house tools. Keep `lights`, `playback`, `players` and `followups` explicitly scoped as in paired tools.
- By default supported HA entities must be exposed to the conversation assistant. With explicit owner approval, `"house_scope": true` in the adapter's private policy additionally includes supported enabled entities outside the default exposure list. This does not edit HA exposure settings or user roles. It can include future supported devices. Lists still require a unique exposed shopping list. Leaving this flag off limits discovery. The legacy lights and playback policies remain independent.
- Optional adapter settings include `"room_aliases": {"Study annex": "Studio"}` and `"readiness": true`. Aliases should map each actual room to one canonical room. Avoid merging distinct spaces. Readiness writes local counts, capability names, timing, match routes and smoke-test status to `.jarvis_paired/readiness.json` at startup. It issues no commands and sends nothing to the model. Remove this flag after commissioning if unwanted.
- Use matching versions of the bridge runtime modules listed in [paired streaming](PAIRED.md), including `home_tools.py`. No long-lived HA credential is needed on the bridge. Verify startup, device selection, local wake and the original fallback. The public code supplies no site settings or credentials.

## Acceptance and rollback

For Core compatibility, copy this directory's `check_assist_core.py` and the adjacent `home_assistant/custom_components/jarvis_input` tree into a fresh directory in a Python environment with the target Core and Wyoming libraries. Run the following from that directory as a separate process. It creates an empty temporary home with synthetic entities. Never import the checker into the running server.

```sh
python3 -I -B check_assist_core.py
```

The check exercises installed intent matching, service arguments, percentage conversion, isolation of the pool cover, a timer lifecycle, list output filtering, the administrator form, readback and replay rejection. Actual services are mocked. It cannot establish device connectivity or validate the microphone. Treat failure as a compatibility issue before a rollout.

From the repository root run `make setup`, `make test`, `make demo-voice` and `make replay-voice`. Tests exercise simulated targets, a real loopback TLS exchange, missing scope, ambiguity, inactivity gaps, stale approvals, duplicate effects and false success reports. Live checks require explicit authorization and isolated doubles first. Check real readbacks against HA, then supervise one reversible fixture change, restore it and verify. Measure time to first useful sound at the satellite separately from bridge time. Keep normal logs free of audio, transcripts, names and service data.

For rollback select the verified local assistant on this satellite first. Stop the correct idle bridge, restore its previous launcher and runtime, restore the previous component and policy as a matched pair, check Core configuration and restart. Preserve original certificates and other settings. Verify the local assistant, affected assistant and protected configuration independently. Revoking an in-memory request does not undo an action already sent.

## Paired Apple TV

With native Assist and playback enabled, configure the optional private policy
field `apple_tvs` as a map of room names to paired Home Assistant device IDs.
Keep the IDs out of source control. The Apple TV remote and player must be
enabled on the same integration entry and assigned to the named room.

Ask “Is the Den Apple TV playing?”, “Pause the Den TV”, “Resume the Den TV”,
“Skip forward on the Den Apple TV” or “Open Stream Plus on the Den Apple TV”.
Skip moves one step forward or backward. App launch uses one matching installed
source, ignoring punctuation and treating + as plus. A sent command might still
be pending. No wake, raw remote keys, deep links or purchases are offered.
Test with synthetic services via `python -m unittest test_television`.
