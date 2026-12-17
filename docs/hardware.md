# Hardware by experiment

This is a reference build. Maintain a private inventory per site with quantity, status, revision, firmware, tested features and missing accessories. A shopping cart or candidate part does not establish ownership.

| Experiment | Minimum | When to expand |
|---|---|---|
| Offline demos | One development machine and synthetic fixtures | No purchase required |
| Room-aware voice | One local Home Assistant instance and two [Voice Preview Edition](https://www.home-assistant.io/voice-pe/) units with 5 V, 2 A USB-C power each | Evaluate a separate microphone array after measuring noisy-room misses |
| Sleep diary | One fixed-view infrared camera with a verified local feed, a stable mount, power and a Unix host | Add a second view for occlusion or put it in the next room for transfers. Test those scenarios separately |
| Wi-Fi motion | One [C5 DevKitC-1 N8R8](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32c5/esp32-c5-devkitc-1/user_guide.html), USB-C data cable, power and an access point | Four total for the proposed custom transmitter and three receivers. Verify 5 GHz CSI separately |
| Radar | One evaluation kit, its matching USB data cable, stable mount and nearby USB host | Select antenna geometry first. Defer raw ADC capture hardware |
| Room map | Tape measure and simple floor plan | Try a one-time phone LiDAR scan before buying a dedicated sensor |

## Camera choice

Use [Tapo C220 RTSP](https://www.tp-link.com/us/support/faq/2680/) or an equivalent tested camera for a portable first setup. Create a camera account, verify the main and substreams locally, and test reconnect, IR glare, downward tilt and WAN loss. Keep all cords and hardware at least three feet from the sleep space and out of reach ([CPSC](https://www.cpsc.gov/Newsroom/Video/Baby-Monitor-Cords-Have-Strangled-Children)).

Treat the G6 Instant as an optional wide-angle comparison. Verify a compatible [UniFi Protect console](https://help.ui.com/hc/en-us/articles/27878858632599-Getting-Started-with-UniFi-Protect), storage configuration and a working exported stream before relying on it. Network management alone does not establish Protect readiness. An inter-site connection introduces a WAN dependency. For a second local view without Protect, try another direct RTSP camera.

Compare actual pixels across the face, focus and exposure at the intended distance. Higher resolution spread over a wider angle can give fewer pixels on a small central target. A second viewpoint helps only if it sees otherwise hidden evidence.

## Radar placement

TI specifies 120° horizontal and 30° vertical coverage for the [IWR6843ISK](https://www.ti.com/tool/IWR6843ISK) and 120° on both axes for the [IWR6843ISK-ODS](https://www.ti.com/tool/IWR6843ISK-ODS). At two meters on axis the standard board spans roughly 1.07 m vertically (2 × distance × tan 15°). This is ideal geometry, not a measured usable range.

For a side view of a single zone, aim the standard board at the target height. For an overhead view or a broad range of heights, check the ODS board and matching demo firmware. Verify antenna configuration and coordinate transforms before buying. Wider coverage may admit extra motion. Neither field of view establishes the ability to resolve two people in contact. Point clouds can omit stationary targets. Score zone activity separately from sleep.

## Reference parts and sourcing

Check exact revisions, power accessories, stock and delivery when ordering. Avoid buying both camera ecosystems just to get a second viewing angle.

- [C220](https://www.bhphotovideo.com/c/product/1817015-REG/tp_link_tapo_c220_pan_tilt_wifi.html) and [G6 Instant](https://www.bhphotovideo.com/c/product/1891069-REG/ubiquiti_networks_uvc_g6_ins_w_us_unifi_g6_instant_4k.html) for camera trials.
- [Standard radar kit](https://www.mouser.com/en/ProductDetail/595-IWR6843ISK) if its vertical coverage fits.
- [C5 development board](https://www.mouser.com/c/?q=ESP32-C5-DevKitC-1-N8R8) with an onboard antenna. If unavailable, [S3 DevKitC](https://www.mouser.com/en/ProductDetail/Espressif-Systems/ESP32-S3-DevKitC-1-N32R16V) is a 2.4 GHz fallback. Verify flash, PSRAM and USB connector for the variant.

## Alternatives

| Alternative | Decision and reason |
|---|---|
| [Reolink E1 Zoom 4K](https://reolink.com/us/product/e1-zoom/) | Direct RTSP and 3× optical zoom. Revisit if eye detail is inadequate. Verify 8MP version and delivery. |
| [Axis M4218-LV](https://www.bhphotovideo.com/c/product/1776755-REG/axis_communications_02679_001_m4218_lv_m42_series_8mp.html) | Wired PoE, adjustable optics. Consider for permanent installation with at least 1.5 m focus distance. |
| [UniFi NVR Instant](https://store.ui.com/us/en/products/unvr-instant) plus drive or CloudKey+ SSD | Only if a deployment needs local Protect. |
| [Inland ESP32-WROOM](https://www.microcenter.com/product/704601/inland-esp32-wroom-core-board-with-usb-c-wifi-bluetooth-dual-core-microcontroller-for-arduino) | Basic CSI fallback. C6 also considered, but lacks C5 dual-band flexibility. |
| [AtomS3R](https://shop.m5stack.com/products/atoms3r-dev-kit) and [ToughC5](https://shop.m5stack.com/products/m5stack-toughc5-iot-dev-kit-esp32-c5) | Compact enclosed S3 versus a larger enclosed C5. Consider for packaging trials. |
| [ESP-CRAB](https://github.com/espressif/esp-csi/tree/master/examples/esp-crab) | Specialized shared-clock C5 hardware. Independent dev boards cannot reproduce that feature through firmware alone. No assembled kit verified. |
| Stereo depth, LiDAR, thermal and UWB | Revisit after measuring errors. Depth may help separate caregiver movement. A second viewing angle may help more with occlusion. |
| [Josh Nano](https://josh.ai/setup/nano), [ReSpeaker XVF3800](https://wiki.seeedstudio.com/respeaker_xvf3800_faq/) and two [Home Assistant Voice units](https://www.home-assistant.io/voice-pe/) | Use stock Voice PE units first. Preserve Cat6, PoE and speaker reference audio. Compare far-field pickup under music and TV noise. Josh microphone audio export remains unverified. |
| Custom C5 circuit board and enclosure | After trials, consider USB-C or PoE, environmental sensors, movement detection for recalibration and a separate microphone array with physical mute. |

Technical references — [Espressif CSI](https://github.com/espressif/esp-csi) · [RuView](https://github.com/ruvnet/RuView) · [Frigate camera configuration](https://docs.frigate.video/configuration/camera_specific/) · [CPSC cord guidance](https://www.cpsc.gov/s3fs-public/5066.pdf)

### Research and code to inspect

- [Nightlight](https://github.com/adnanakil/nightlight) for sleep diary ideas, [Sextant](https://github.com/davidcoulson/sextant) for room attribution and [Xiaomi MiLoCo](https://github.com/XiaoMi/xiaomi-miloco) for visual home context. Evaluate implementations against the same fixtures before reuse.
- [Infant sleep classification from crib video](https://openaccess.thecvf.com/content/WACV2025W/CV4Small/papers/Moezzi_Classification_of_Infant_Sleep-Wake_States_from_Natural_Overnight_In-Crib_Sleep_WACVW_2025_paper.pdf) is a useful baseline. In-crib overnight performance may change substantially for a younger infant sleeping in someone's arms.
- [Neonatal movement detection](https://link.springer.com/article/10.1186/s12887-024-05238-4) addresses motion. A published [multisensor study protocol](https://www.frontiersin.org/journals/digital-health/articles/10.3389/fdgth.2026.1970306/full) describes planned evaluation. Neither establishes the incremental sleep accuracy of depth in this home.

[Project overview](../README.md)
