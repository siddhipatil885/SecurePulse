import React from 'react';
import type { Camera } from '../types';
import './DataPanels.css';

interface CameraStatusProps {
  cameras: Camera[];
}

const CameraStatus: React.FC<CameraStatusProps> = ({ cameras }) => {
  return (
    <div className="data-panel">
      <div className="panel-header">
        <h2 className="panel-title">Camera Status</h2>
      </div>
      <div className="panel-content">
        <div className="camera-list">
          {cameras.map(cam => {
            const fps = cam.healthDetails?.cameraFps;
            const retries = cam.healthDetails?.reconnectionAttempts ?? 0;
            const label = cam.status === 'disabled' ? 'Disabled' : cam.healthStatus ?? 'unknown';
            return (
              <div key={cam.id} className="camera-status-item">
                <div className="camera-status-name">
                  {cam.name}
                  {typeof fps === 'number' && ` (${fps.toFixed(1)} fps)`}
                  {retries > 0 && ` · retries: ${retries}`}
                </div>
                <div className={`camera-status-indicator ${cam.status}`}>
                  <span className="status-dot"></span>
                  {label}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export default CameraStatus;
