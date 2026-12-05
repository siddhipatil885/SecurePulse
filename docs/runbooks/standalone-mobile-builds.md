# SecurePulse standalone mobile builds

This guide prepares the Reporter and Marshal Expo apps for standalone Android and iOS builds. It does not run EAS builds or create signing credentials. Build identifiers and app names below are intentionally stable; do not change them after store distribution without an explicit migration plan.

## App configuration audit

| Setting | Reporter | Marshal |
|---|---|---|
| Expo / React Native | SDK `~58.1.0`, RN `0.88.1`, React `19.3.0` | SDK `~58.1.0`, RN `0.88.1`, React `19.3.0` |
| Display name / slug | `SecurePulse Reporter` / `securepulse-reporter` | `SecurePulse Marshal` / `securepulse-marshal` |
| iOS bundle ID | `com.securepulse.reporter` | `com.securepulse.marshal` |
| Android application ID | `com.securepulse.reporter` | `com.securepulse.marshal` |
| URL scheme | `securepulse-reporter://` | `securepulse-marshal://` |
| Icon / splash | App-specific PNG icon, Android adaptive icon and splash mark | App-specific PNG icon, Android adaptive icon and splash mark |
| Location | Foreground only, when reporter chooses to attach location | Foreground plus background during active response; Android location foreground service |
| Camera / media | Camera permission blocked; system photo/video library selection enabled | Camera permission for onboarding/evidence capture; microphone permission blocked |
| Push | Expo notifications plugin; runtime emergency and update Android channels | Expo notifications plugin, bundled assignment alarm, high-importance dispatch channel |

The Reporter only selects existing photos/videos and does not capture from the camera, so its camera permission remains disabled. Marshal background location is used for assignment-scoped response tracking and is requested only after foreground access. Android and iOS background-location review and device behavior still need platform acceptance. See [Expo location permission requirements](https://docs.expo.dev/versions/v58.0.0/sdk/location/).

## Local environment

Use Node 24 LTS. For each app, from its directory:

```powershell
npm ci
Copy-Item .env.example .env
```

Set `EXPO_PUBLIC_SERVER_URL` to the phone-reachable backend origin, including any reverse-proxy prefix but excluding `/api/v1`. Development may use an allowed LAN HTTP URL. Preview and production must use the deployed HTTPS URL. Set `EXPO_PUBLIC_EXPO_PROJECT_ID` after the app has its own Expo/EAS project. These values are public client configuration and are embedded in the app bundle.

Never place passwords, JWT signing secrets, Expo push access tokens, FCM service-account JSON, APNs keys, or signing credentials in `.env`, `EXPO_PUBLIC_*`, app config, or the application bundle. `EXPO_PUSH_ACCESS_TOKEN` belongs only in the backend's protected environment. Keep local `.env` files ignored by Git.

## Link each app to EAS and set environments

Sign in to an Expo account and initialize each app independently. Do not copy one project's ID to both apps. Review any changes made by `eas init` and preserve the existing dynamic app config and signing setup.

```powershell
# Run once from mobile/reporter-app, then repeat from mobile/marshal-app.
npx eas-cli@latest login
npx eas-cli@latest init
```

For each EAS project, create `EXPO_PUBLIC_SERVER_URL` and `EXPO_PUBLIC_EXPO_PROJECT_ID` in the `development`, `preview`, and `production` environments. Use the actual URL and that app's own project UUID:

```powershell
npx eas-cli@latest env:set --name EXPO_PUBLIC_SERVER_URL --value "http://PHONE_REACHABLE_DEV_HOST:8000" --environment development --visibility plaintext
npx eas-cli@latest env:set --name EXPO_PUBLIC_SERVER_URL --value "https://PREVIEW_API_HOST" --environment preview --visibility plaintext
npx eas-cli@latest env:set --name EXPO_PUBLIC_SERVER_URL --value "https://PRODUCTION_API_HOST" --environment production --visibility plaintext
npx eas-cli@latest env:set --name EXPO_PUBLIC_EXPO_PROJECT_ID --value "THIS_APP_EAS_PROJECT_UUID" --environment development --visibility plaintext
npx eas-cli@latest env:set --name EXPO_PUBLIC_EXPO_PROJECT_ID --value "THIS_APP_EAS_PROJECT_UUID" --environment preview --visibility plaintext
npx eas-cli@latest env:set --name EXPO_PUBLIC_EXPO_PROJECT_ID --value "THIS_APP_EAS_PROJECT_UUID" --environment production --visibility plaintext
```

`eas.json` explicitly maps each profile to its matching EAS environment. Expo documents profile environment selection in [EAS environment variables](https://docs.expo.dev/eas/environment-variables/usage/).

## Push and signing credentials

Configure push credentials under each app's own EAS project. Android push requires Firebase Cloud Messaging v1 credentials; iOS push requires Apple APNs credentials. Upload/manage those credentials through EAS credentials flows and do not commit the source JSON/key files. The backend Expo access token is configured only on the backend. The Android assignment sound is bundled in the Marshal app; users and OS notification-channel settings can still mute it.

Android signing requires an Android upload/release keystore, which EAS can generate and manage or use from a secure existing source. iOS requires an Apple Developer account and distribution signing credentials. Development/preview iOS internal builds use device provisioning; register tester device UDIDs before building. Store builds require the corresponding Play Console/App Store release setup. See [EAS Build](https://docs.expo.dev/build/) and [internal distribution](https://docs.expo.dev/tutorial/eas/internal-distribution-builds/).

## Validate before requesting a native build

Run these from each app directory after `npm ci` and environment setup:

```powershell
npm run typecheck
# Reporter app only (runs its Vitest, Jest/navigation, and configured integration checks)
npm test
# Marshal app only
node --test
npx expo install --check
npx expo-doctor@latest
npx expo config --type public --json
npx eas-cli@latest config --platform android --profile development --json
npx eas-cli@latest config --platform ios --profile production --json
npx expo export --platform android --output-dir dist/phase3-android
npx expo export --platform ios --output-dir dist/phase3-ios
```

Bundle exports validate JavaScript and assets only; they are not APK, AAB, or IPA native builds. The Reporter integration test may require the isolated backend prerequisites documented in its README.

## Native build commands

These commands submit builds to EAS and can consume paid build quota or use signing credentials. Run them only after reviewing environment values, app IDs, Apple/Google account setup, and credential selection. They were not run for this work.

```powershell
# Development client for a physical Android device (internal APK)
npx eas-cli@latest build --profile development --platform android
# Development client for registered iOS devices (internal IPA; Apple provisioning required)
npx eas-cli@latest build --profile development --platform ios

# Internal QA: Android APK and iOS ad hoc IPA
npx eas-cli@latest build --profile preview --platform android
npx eas-cli@latest build --profile preview --platform ios

# Store distribution: Android AAB and signed iOS store IPA
npx eas-cli@latest build --profile production --platform android
npx eas-cli@latest build --profile production --platform ios
```

Use the same commands once from `mobile/reporter-app` and once from `mobile/marshal-app`. EAS build handles cloud native compilation and signing prompts/managed credentials; no binary exists until the command completes successfully. For iOS preview, register devices first with `npx eas-cli@latest device:create` and rebuild provisioning as prompted.

## Acceptance still required

Install signed native builds on physical Android and iOS devices. Verify cold start and splash rendering, notification permission prompts, foreground/background/terminated push behavior, emergency and marshal sound channels, deep links, photo/video selection or camera capture, location prompts, active-response background tracking, server reachability, token refresh, and logout cleanup. Expo Go and JavaScript exports do not verify these native behaviors. Android background location and iOS Always access require clear user-facing justification and may require store review approval.
