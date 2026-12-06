"""Check Metro's status, Android manifest and JS bundle on the actual host PC."""
import argparse
import json
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def check(host, port):
    origin = f"http://{host}:{port}"
    try:
        with urlopen(origin + "/status", timeout=5) as response:
            if response.read(1024).decode() != "packager-status:running":
                raise ValueError("port is not a running Metro server")
        request = Request(origin, headers={"expo-platform": "android", "accept": "application/expo+json,application/json"})
        with urlopen(request, timeout=30) as response:
            manifest = json.load(response)
        bundle = manifest.get("launchAsset", {}).get("url") or manifest.get("bundleUrl")
        parsed = urlsplit(bundle or "")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("manifest contains no Android bundle URL")
        if parsed.hostname in {"localhost", "127.0.0.1", "0.0.0.0"}:
            raise ValueError("manifest advertises a loopback bundle URL the phone cannot reach")
        # Only request a bundle from the exact host being diagnosed.
        if parsed.hostname != host or parsed.port != port:
            raise ValueError(f"manifest advertises another host/port: {parsed.hostname}:{parsed.port}")
        with urlopen(bundle, timeout=180) as response:
            if not response.read(1):
                raise ValueError("empty JavaScript bundle")
        print(f"PASS {host}:{port}: Metro, Android manifest and bundle respond")
        return True
    except Exception as error:
        # Never echo manifest contents, env values, QR tokens or account data.
        print(f"FAIL {host}:{port}: {type(error).__name__}: {error}")
        return False


def main():
    import ipaddress
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, type=ipaddress.IPv4Address)
    args = parser.parse_args()
    results = [check(str(args.host), port) for port in (8081, 8082)]
    print("Also open http://HOST:8081/status and :8082/status in the phone browser.")
    print("A host-side PASS does not verify Wi-Fi isolation, phone VPN or firewall access.")
    raise SystemExit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
