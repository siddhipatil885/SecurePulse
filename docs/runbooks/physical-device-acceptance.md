# Android and iOS acceptance

Run this drill on a physical Android phone and a physical iPhone using native
development or release builds of both apps. Use a test property, provisioned
owner and approved marshal accounts, a reachable HTTPS backend, and configured
Expo push credentials. The [owner setup](../../mobile/reporter-app/README.md)
and [marshal setup](../../mobile/marshal-app/README.md) cover the build and
provider configuration.

For each platform, record OS version, app build, backend commit, network type,
permission state, expected and observed outcome, and elapsed time. Use a fresh
offer for each delivery test. Keep tokens, identity documents and identifiable
coordinates out of shared test records.

| Drill | Pass condition |
| --- | --- |
| Push in foreground, background, and after ordinary app termination | A fresh offer reaches the marshal device. The correct assignment opens when tapped after sign-in. Record delivery time and actual sound/vibration behavior for each state. |
| Notification permission denied and restored | The app remains usable. After restoring permission, reopen and confirm registration with a new offer. |
| Location permission denied, foreground only, and background allowed | Permission denial causes no crash. With foreground permission, dashboard and owner app show the current point while the marshal is active. With background permission, repeat while locked or using another app. |
| Stop sharing | Close the assignment or sign out. Confirm new points stop and the operator no longer sees an active responder position. |
| Maps handoff | Open directions for a report with coordinates and one with an address only. Verify the destination in the external maps app and return to the same assignment. |
| Network loss and recovery | Disconnect Wi-Fi and cellular during an active response. Observe stale location handling, reconnect, and confirm fresh points resume. Verify that a failed status action can be retried without advancing twice. Verify a failed report attachment retry does not create another incident. |
| Close and export | Submit the investigation, approve it from the dashboard, then verify the JSON and printable reports include captured points. Open the ZIP, verify available camera or owner evidence and marshal uploads, and check the manifest for omissions. |

Record force-stop separately from ordinary termination. Note battery saver,
focus mode, and notification channel settings when delivery or cadence differs.
