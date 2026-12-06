# Anonymous visit snapshots (free Frigate)

SecurePulse uses the free Frigate event ID as an anonymous visit/track ID. No
Frigate+, face recognition, identity embeddings or cross-camera matching is
required. Another Frigate track ID is a fresh visit, even for the same person.

Frigate saves one best snapshot per tracked object. Its MQTT updates announce
better selected frames as well as zone changes. SecurePulse stores one SNAPSHOT
evidence reference per incident, updates that same row with the selected frame's
time, score and box, and ignores older frame metadata. It does not download a
new file or insert another evidence row for each MQTT update. Selection remains
Frigate's decision, which can consider attributes and size as well as confidence.

Incident correlation and escalation continue independently. A new restricted-zone
incident keeps its own evidence reference; deduplication never suppresses its
incident, notification or clip. Existing incidents keep their snapshot row when
severity increases. Clips and video recording are unchanged.

These are references to Frigate's best-frame API, not frozen images of the exact
zone-entry or escalation instant. During tracking that API can return an improved
image. Once tracking ends, Frigate retention governs availability. Historical
evidence metadata records the latest selected frame announced to SecurePulse;
it does not assert that a mutable API image is an immutable forensic capture.

Enable `snapshots.enabled: true` in your existing Frigate configuration and
retain the existing recording settings. Do not add a second snapshot MQTT
consumer or enable a paid service. See the official
[snapshot settings](https://docs.frigate.video/configuration/snapshots) and
[MQTT event contract](https://docs.frigate.video/integrations/mqtt).
