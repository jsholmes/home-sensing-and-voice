# Jarvis Mac pilot

This text-only client tests room questions without adding a Home Assistant integration or changing a satellite. It uses SwiftUI and the on-device Foundation Models framework. Tested with the macOS 27 SDK and Swift 6.4. Enable Apple Intelligence for classification. The reader uses /usr/bin/python3. No third-party packages.

Run from this directory with a new destination outside the checkout.

```sh
out=$(mktemp -d)
sh build.sh "$out"
"$out/Jarvis.app/Contents/MacOS/Jarvis" --test
"$out/Jarvis.app/Contents/MacOS/Jarvis" --ask "How cold is the demo studio?" "Which room is coldest?"
```

The default reader uses synthetic rooms. An optional second build argument selects a trusted private Python reader, copied into the app before signing. Keep that build private. The reader accepts no input and prints a JSON object keyed by unique room labels. Each record has a Unix timestamp in seconds (t) and a Fahrenheit number or null (v). Use source observation time, never fetch time. Null, future and ten-minute-old readings are excluded. Refresh retrieves another snapshot. A future sensing service can supply a filtered projection in this format. No identity inference or actuation is supported.

To roll back, quit the app and remove that standalone build. There is no login item, listener or server configuration.
