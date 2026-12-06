# Owner and marshal QR startup on the Frigate host

`java.io.IOException: Failed to download remote update` in Expo Go happens
before SecurePulse JavaScript starts. First check Metro's manifest and bundle
connection. A running Docker backend and a valid test account do not verify
that connection. Do not disable Expo updates or change authentication to fix it.

Run these commands on the actual PC generating the QR, from the repository root.
Use its current Wi-Fi IPv4 address (`ipconfig`); the example is `192.168.0.102`.

1. Ensure **both** `mobile/reporter-app/.env` and `mobile/marshal-app/.env` exist
   (copy their `.env.example` only if missing). With the backend environment
   files already configured, run:

   ```powershell
   py -3 backend/scripts/configure_client_host.py --host 192.168.0.102
   ```

   This preserves credentials and sets both apps' API origin. Restart the
   backend using your existing Docker deployment command to apply bind changes.

2. Open a PowerShell terminal for the owner app:

   ```powershell
   cd mobile/reporter-app
   $env:REACT_NATIVE_PACKAGER_HOSTNAME='192.168.0.102'
   npm start -- --clear
   ```

3. Open a **second** PowerShell terminal for the marshal app:

   ```powershell
   cd mobile/marshal-app
   $env:REACT_NATIVE_PACKAGER_HOSTNAME='192.168.0.102'
   npm start -- --clear
   ```

   Startup defaults explicitly to Expo Go and LAN. Owner uses port **8081**,
   marshal **8082**. Scan each terminal's new QR in an SDK 58-compatible Expo Go.
   `exp://192.168.0.102:8082` opens the marshal app, not the owner app.
   For an installed development build use `npm start -- --dev-client` instead.

4. From the root in a third terminal:

   ```powershell
   py -3 backend/scripts/diagnose_mobile_qr.py --host 192.168.0.102
   ```

   This fetches Metro status, the Android manifest and its JavaScript bundle
   for both apps. A failing bundle check should also print a useful error in
   the corresponding Metro terminal. Do not share `.env` files or test passwords.

5. In the **phone browser**, open `http://192.168.0.102:8081/status` and
   `http://192.168.0.102:8082/status`. Each must display
   `packager-status:running`. Keep the phone on the same Wi-Fi. If the PC test
   passes but the phone test fails, check phone/PC VPN routing, guest Wi-Fi
   isolation and Windows Firewall's Node.js permission for the private network.
   The supplied screenshot has a VPN key icon; check that VPN's LAN access.
   Do not disable the firewall globally or forward these ports to the internet.

6. If LAN routing cannot be repaired immediately, stop that app's Metro and run
   `npm start -- --tunnel --clear`, accepting Expo's tunnel dependency setup if
   needed, then scan the **new** QR. A tunnel requires internet access and only
   carries Metro; the app still needs to reach `EXPO_PUBLIC_SERVER_URL` separately.

Expo Go does not support all native background-location and remote-push
features. Validate those using the existing development-build profiles in the
[standalone mobile runbook](standalone-mobile-builds.md).

References: [Expo CLI connection options](https://docs.expo.dev/more/expo-cli/),
[Expo development server](https://docs.expo.dev/get-started/start-developing/).
