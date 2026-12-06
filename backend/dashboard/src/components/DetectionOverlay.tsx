import React, { useLayoutEffect, useState } from 'react';
import type { PersonTrack } from '../types';
import { projectBox, projectPoint, type NormalizedPoint } from './overlayGeometry';
import './DetectionOverlay.css';

export interface PerimeterZoneOverlay {
  id?: number;
  external_id: string;
  name: string;
  polygon: NormalizedPoint[];
  active: boolean;
  sensitivity: number;
  minimum_confidence: number;
  minimum_dwell_seconds?: number;
}

interface DetectionOverlayProps {
  video: HTMLVideoElement | null;
  tracks: PersonTrack[];
  zones?: PerimeterZoneOverlay[];
  debug?: boolean;
  fitMode?: 'cover' | 'contain';
}

interface RenderedBox {
  track: PersonTrack;
  left: number;
  top: number;
  width: number;
  height: number;
}

interface RenderedZone {
  zone: PerimeterZoneOverlay;
  points: NormalizedPoint[];
  labelLeft: number;
  labelTop: number;
}

const classColors: Record<string, string> = {
  person: '#3b82f6',
  pistol: '#22c55e',
  firearm: '#22c55e',
  knife: '#f97316',
  bicycle: '#4cc9f0',
  car: '#4cc9f0',
  motorcycle: '#f4a261',
  bus: '#f4a261',
  truck: '#f4a261',
  cat: '#c77dff',
  dog: '#c77dff',
};

function objectColor(objectType: string): string {
  return classColors[objectType.toLowerCase()] ?? '#ffd166';
}

function calculateBoxes(video: HTMLVideoElement | null, tracks: PersonTrack[], fitMode: 'cover' | 'contain'): RenderedBox[] {
  if (!video) return [];
  const container = video.parentElement;
  if (!container) return [];
  const containerWidth = container.clientWidth;
  const containerHeight = container.clientHeight;
  if (!containerWidth || !containerHeight) return [];

  // Backend boxes are already normalized to the detector frame. Map them
  // through the video's displayed rectangle, including cover/contain offsets.
  // Multiplying by detector dimensions again misaligns higher-resolution video.
  return tracks.flatMap((track) => {
    if (!track.boundingBox) return [];
    const sourceWidth = video.videoWidth || track.frameWidth;
    const sourceHeight = video.videoHeight || track.frameHeight;
    if (!sourceWidth || !sourceHeight) return [];
    const box = projectBox(track.boundingBox, containerWidth, containerHeight, sourceWidth, sourceHeight, fitMode);
    return [{
      track,
      left: box.x,
      top: box.y,
      width: box.width,
      height: box.height,
    }];
  });
}

function calculateZones(
  video: HTMLVideoElement | null,
  zones: PerimeterZoneOverlay[],
  fitMode: 'cover' | 'contain',
): RenderedZone[] {
  if (!video || !zones.length) return [];
  const container = video.parentElement;
  if (!container) return [];
  const containerWidth = container.clientWidth;
  const containerHeight = container.clientHeight;
  if (!containerWidth || !containerHeight) return [];
  const sourceWidth = video.videoWidth || 1280;
  const sourceHeight = video.videoHeight || 720;
  return zones
    .filter((zone) => zone.active && zone.polygon.length >= 3)
    .map((zone) => {
      const points = zone.polygon.map((pt) =>
        projectPoint(pt, containerWidth, containerHeight, sourceWidth, sourceHeight, fitMode),
      );
      const minX = Math.min(...points.map((pt) => pt.x));
      const minY = Math.min(...points.map((pt) => pt.y));
      return {
        zone,
        points,
        labelLeft: Math.max(4, minX),
        labelTop: Math.max(26, minY),
      };
    });
}

const DetectionOverlay: React.FC<DetectionOverlayProps> = ({ video, tracks, zones = [], debug = false, fitMode = 'cover' }) => {
  const [boxes, setBoxes] = useState<RenderedBox[]>([]);
  const [renderedZones, setRenderedZones] = useState<RenderedZone[]>([]);

  useLayoutEffect(() => {
    const update = () => {
      setBoxes(calculateBoxes(video, tracks, fitMode));
      setRenderedZones(calculateZones(video, zones, fitMode));
    };
    update();
    if (!video) return undefined;
    const observer = new ResizeObserver(update);
    observer.observe(video);
    if (video.parentElement) observer.observe(video.parentElement);
    video.addEventListener('loadedmetadata', update);
    video.addEventListener('resize', update);
    video.addEventListener('emptied', update);
    return () => {
      observer.disconnect();
      video.removeEventListener('loadedmetadata', update);
      video.removeEventListener('resize', update);
      video.removeEventListener('emptied', update);
    };
  }, [video, tracks, zones, fitMode]);

  return (
    <div className="detection-overlay" aria-label={`${tracks.length} currently tracked objects`}>
      {renderedZones.length > 0 && (
        <svg className="perimeter-overlay" aria-label="Configured perimeter zones">
          {renderedZones.map(({ zone, points }) => (
            <g key={zone.external_id} data-zone-id={zone.external_id}>
              <polygon
                className="perimeter-zone"
                points={points.map((pt) => `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(' ')}
              />
              {points.map((pt, idx) => (
                <circle
                  key={`${zone.external_id}-pt-${idx}`}
                  className="perimeter-zone-handle"
                  cx={pt.x}
                  cy={pt.y}
                  r={4}
                />
              ))}
            </g>
          ))}
        </svg>
      )}
      {renderedZones.map(({ zone, labelLeft, labelTop }) => (
        <div
          key={`${zone.external_id}-label`}
          className="perimeter-zone-label"
          style={{ left: labelLeft, top: labelTop }}
        >
          {zone.name} · S{zone.sensitivity} · ≥{Math.round(zone.minimum_confidence * 100)}%
        </div>
      ))}
      {boxes.map(({ track, left, top, width, height }) => (
        <div
          className={`detection-box detection-box-${track.objectType.toLowerCase().replace(/[^a-z0-9_-]/g, '-')}`}
          key={track.trackId}
          data-track-id={track.trackId}
          style={{ left, top, width, height, '--detection-color': objectColor(track.objectType) } as React.CSSProperties}
        >
          <span className="person-box-label">
            {track.objectType.toUpperCase()} {Math.round(track.confidence * 100)}%
          </span>
          {debug && <span className="person-box-debug">{track.trackId} · {Math.round(track.confidence * 100)}%</span>}
        </div>
      ))}
    </div>
  );
};

export default DetectionOverlay;
