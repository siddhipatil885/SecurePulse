# Phase 2 push notification delivery

## Local implementation

Emergency and incident notifications use the existing `NotificationOutbox` and `NotificationAttempt` records and the opt-in Expo worker. Outbox dedupe keys prevent duplicate event creation; the worker tracks per-device tickets and receipts, retries transient provider failures with bounded backoff, and disables Expo tokens returned as `DeviceNotRegistered`. Each retry rechecks the active account, property membership, device registration, and notification preference. Provider delivery remains disabled unless `DISPATCH_NOTIFICATION_PROVIDER=expo` (or the existing routing mode) is explicitly configured.

Payloads include a stable notification type, outbox identifier, authorized record identifiers, property name, and an in-app route. They omit addresses, reporter names, descriptions, and evidence contents. Emergency SOS and escalation payloads request high-priority delivery and use the Android `emergency-alerts` channel; marshal assignment offers use the existing `dispatch-alerts` channel and bundled alarm sound. The marshal app's foreground alarm can be acknowledged/silenced in-app. These settings cannot override OS restrictions, channel settings, silent mode, Do Not Disturb, or user choices.

Reporter and marshal clients register Expo tokens against persistent per-installation device IDs, refresh registration on token changes, and support multiple devices. Reporter logout revokes the account's push registrations on the backend. Marshal sign-out unregisters its device and also calls the same account logout endpoint. Token ownership is scoped to the authenticated account; invalid Expo tokens are deactivated.

The mobile clients route incident notifications to incident details and marshal offers to assignment details. Evidence events link to the incident/assignment record; evidence itself remains behind the existing authenticated API. The web dashboard does not have a browser push/service-worker integration; it continues to display incident and evidence data through its existing dashboard refresh/realtime architecture.

## Verification status

Automated tests use an HTTPX mock transport and test fixtures only; no live Expo notification is sent. Existing backend tests cover ticket/receipt handoff, duplicate-send prevention after an accepted ticket, provider failure retries, invalid-token cleanup, and preference/membership checks. Phase 2 tests additionally cover emergency payload priority/routing and safe copy, notification type mapping, registration authentication, token refresh, and multiple devices. These checks do not prove device receipt or presentation.

## Physical-device acceptance plan

Use non-production test accounts and a test property. Configure an EAS project and development/release builds with Android FCM v1 and Apple APNs credentials. Configure the backend Expo access token if required by the project. Keep provider delivery disabled outside the controlled test environment. Record app build, OS version, channel/permission state, outbox ID, Expo ticket/receipt, and observed device behavior for each run.

| Platform/state | Procedure | Verify |
|---|---|---|
| Android foreground | Open reporter and marshal apps, then generate a test notification through the outbox test path. | Foreground banner/list behavior; marshal assignment alarm and acknowledgement; tap route opens the correct incident or assignment. |
| Android background | Send the app to background, enqueue a controlled notification, then tap it. | OS notification presentation and deep-link target; note channel sound/vibration and permission state. |
| Android terminated | Force-stop/terminate the app, enqueue a notification, tap it, and sign in if prompted. | OS delivery and cold-start routing; record OS/vendor restrictions and whether the app can restore a valid session. |
| iOS foreground | Keep each app open and enqueue a controlled test notification. | Foreground presentation and in-app routing; verify sound under current Focus/silent settings. |
| iOS background | Background the app, enqueue a controlled notification, then tap it. | APNs presentation and deep-link target. |
| iOS terminated | Terminate the app, enqueue a controlled notification, tap it, and sign in if prompted. | APNs presentation and cold-start route; record any platform-specific delay or restriction. |
| Sound | Test marshal assignment and emergency channels with allowed sound, muted channel, silent mode, Focus/Do Not Disturb, and reduced volume. | Sound follows platform, channel, and user settings. Do not treat a push as a guaranteed alarm override. |
| Token refresh | Reinstall or refresh the native push token in a test build, then register and send to that device. | Same installation's device record is updated; the old duplicate token row is inactive; a second device remains independently registered. |
| Duplicate and outage | Replay an outbox row after an accepted ticket; separately simulate provider failure in automated tests. | Accepted tickets are receipt-checked without a second send; transient provider errors retry and eventually exhaust with tracked failure. |

## External requirements and limitations

- EAS project IDs, native development/release builds, FCM v1 and APNs credentials, user notification permissions, and physical Android/iOS devices are required for live acceptance.
- Expo ticket/receipt success means provider handoff, not proof that a user saw or heard the notification.
- OS background/terminated behavior, notification sound and alarm acknowledgement have not been physically verified in this work session.
- Expo push is the configured delivery adapter. There is no independent direct FCM/APNs provider implementation or guaranteed out-of-band emergency channel.
- Browser dashboard push is not implemented. Dashboard lifecycle/evidence tracking remains available through its existing authenticated dashboard refresh/realtime behavior.
- Incident notification preferences remain enforced by the existing worker. Test emergency delivery with the dispatch-updates preference enabled.
