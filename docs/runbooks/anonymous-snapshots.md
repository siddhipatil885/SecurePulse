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

For person tracks, a perimeter incident opening or severity increase also records
the current Frigate frame time as separate evidence. The evidence viewer reads
that frame from the original camera's recording. Replayed messages and routine
updates do not create extra frames. Clip handling and video settings are independent.

The visit snapshot follows Frigate's best-frame API, so the image can improve
during tracking. An incident-time frame uses the timestamp reported by Frigate
and is available after the corresponding recording segment is ready, as long as
Frigate retains it. With recording disabled or the segment expired, the incident
remains available and its best visit snapshot follows the snapshot retention policy.
Both images are served by reference, so SecurePulse does not store extra copies.

Enable `snapshots.enabled: true` in your existing Frigate configuration and
retain the existing recording settings. Do not add a second snapshot MQTT
consumer or enable a paid service. See the official
[snapshot settings](https://docs.frigate.video/configuration/snapshots) and
[MQTT event contract](https://docs.frigate.video/integrations/mqtt), and
[recorded frame API](https://docs.frigate.video/integrations/api/get-snapshot-from-recording-camera-name-recordings-frame-time-snapshot-format-get/).
