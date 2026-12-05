import React, { useState } from 'react';
import {
  discoverPropertyCameras,
  registerPropertyCamera,
  validatePropertyCamera,
  type CameraValidationResult,
  type DiscoveredCamera,
} from '../api';
import './CameraOnboardingWizard.css';

interface CameraOnboardingWizardProps {
  propertyId: number;
  propertyName: string;
  onRegistered: (cameraId: string) => void;
  onClose: () => void;
}

type Step = 'discover' | 'credentials' | 'confirm';

const CameraOnboardingWizard: React.FC<CameraOnboardingWizardProps> = ({
  propertyId,
  propertyName,
  onRegistered,
  onClose,
}) => {
  const [step, setStep] = useState<Step>('discover');
  const [networkCidr, setNetworkCidr] = useState('192.168.1.0/24');
  const [discovered, setDiscovered] = useState<DiscoveredCamera[]>([]);
  const [discoverBusy, setDiscoverBusy] = useState(false);
  const [discoverNote, setDiscoverNote] = useState('');

  const [protocol, setProtocol] = useState<'onvif' | 'manual_rtsp'>('manual_rtsp');
  const [rtspUrl, setRtspUrl] = useState('');
  const [streamProfile, setStreamProfile] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');

  const [validateBusy, setValidateBusy] = useState(false);
  const [validation, setValidation] = useState<CameraValidationResult | null>(null);

  const [cameraName, setCameraName] = useState('');
  const [location, setLocation] = useState('');
  const [registerBusy, setRegisterBusy] = useState(false);
  const [error, setError] = useState('');

  async function runDiscovery(event: React.FormEvent) {
    event.preventDefault();
    setDiscoverBusy(true);
    setError('');
    setDiscoverNote('');
    try {
      const devices = await discoverPropertyCameras(propertyId, networkCidr);
      setDiscovered(devices);
      if (devices.length === 0) {
        setDiscoverNote('No ONVIF cameras responded on this subnet. You can continue with Manual RTSP below.');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to scan local network.');
    } finally {
      setDiscoverBusy(false);
    }
  }

  function selectDiscovered(device: DiscoveredCamera) {
    const profile = device.profiles[0];
    setProtocol('onvif');
    setStreamProfile(profile?.name ?? profile?.token ?? '');
    setRtspUrl(profile?.rtsp_url ?? `rtsp://${device.ip_address}:554/stream1`);
    setCameraName((current) => current || [device.manufacturer, device.model].filter(Boolean).join(' ') || `Camera ${device.ip_address}`);
    setValidation(null);
    setError('');
    setStep('credentials');
  }

  async function runValidation(event: React.FormEvent) {
    event.preventDefault();
    setValidateBusy(true);
    setError('');
    setValidation(null);
    try {
      const result = await validatePropertyCamera(propertyId, {
        rtsp_url: rtspUrl,
        username: username.trim() || undefined,
        password: password || undefined,
        capture_preview: true,
      });
      setValidation(result);
      if (!result.reachable || !result.authenticated) {
        setError(result.message);
      } else {
        if (!cameraName.trim()) {
          setCameraName('Shop Camera');
        }
        setStep('confirm');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Camera validation failed.');
    } finally {
      setValidateBusy(false);
    }
  }

  async function handleRegister(event: React.FormEvent) {
    event.preventDefault();
    if (!cameraName.trim()) {
      setError('Enter a camera name.');
      return;
    }
    setRegisterBusy(true);
    setError('');
    try {
      const created = await registerPropertyCamera(propertyId, {
        property_id: propertyId,
        name: cameraName.trim(),
        location: location.trim() || null,
        rtsp_url: rtspUrl.trim(),
        username: username.trim() || undefined,
        password: password || undefined,
        stream_profile: streamProfile.trim() || undefined,
        discovery_protocol: protocol,
        enabled: true,
        detect_width: validation?.width ?? 1280,
        detect_height: validation?.height ?? 720,
        detect_fps: 5,
      });
      setPassword('');
      onRegistered(String(created.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to register camera.');
    } finally {
      setRegisterBusy(false);
    }
  }

  return (
    <section className="camera-wizard" aria-label="Camera onboarding wizard">
      <div className="camera-wizard-header">
        <div>
          <p className="camera-wizard-eyebrow">CAMERA ONBOARDING · {propertyName}</p>
          <h2>Add IP or RTSP Camera</h2>
        </div>
        <button type="button" className="camera-wizard-close" onClick={onClose}>Close</button>
      </div>

      <ol className="camera-wizard-steps" aria-label="Wizard steps">
        <li className={step === 'discover' ? 'active' : 'done'}>1. Discover / Source</li>
        <li className={step === 'credentials' ? 'active' : step === 'confirm' ? 'done' : ''}>2. Credentials &amp; Validate</li>
        <li className={step === 'confirm' ? 'active' : ''}>3. Name &amp; Activate</li>
      </ol>

      {error && <p className="camera-wizard-error" role="alert">{error}</p>}

      {step === 'discover' && (
        <div className="camera-wizard-panel">
          <form onSubmit={(e) => void runDiscovery(e)} className="camera-wizard-row">
            <label>
              Authorized Local Subnet (CIDR)
              <input
                type="text"
                value={networkCidr}
                onChange={(e) => setNetworkCidr(e.target.value)}
                placeholder="192.168.1.0/24"
              />
            </label>
            <button type="submit" disabled={discoverBusy}>
              {discoverBusy ? 'Scanning local subnet…' : 'Discover ONVIF cameras'}
            </button>
          </form>

          {discoverNote && <p className="camera-wizard-note">{discoverNote}</p>}

          {discovered.length > 0 && (
            <ul className="camera-wizard-devices">
              {discovered.map((device) => (
                <li key={device.ip_address}>
                  <div>
                    <strong>{device.manufacturer || 'ONVIF Device'} {device.model || ''}</strong>
                    <span>{device.ip_address}:{device.port}</span>
                    {device.profiles.length > 0 && (
                      <span>{device.profiles.map((p) => p.resolution ? `${p.name} (${p.resolution})` : p.name).join(', ')}</span>
                    )}
                  </div>
                  <button type="button" onClick={() => selectDiscovered(device)}>Select camera</button>
                </li>
              ))}
            </ul>
          )}

          <div className="camera-wizard-actions">
            <button
              type="button"
              onClick={() => {
                setProtocol('manual_rtsp');
                setError('');
                setStep('credentials');
              }}
            >
              Enter RTSP URL manually →
            </button>
          </div>
        </div>
      )}

      {step === 'credentials' && (
        <form onSubmit={(e) => void runValidation(e)} className="camera-wizard-panel">
          <label>
            RTSP Stream URL
            <input
              type="text"
              required
              value={rtspUrl}
              onChange={(e) => setRtspUrl(e.target.value)}
              placeholder="rtsp://192.168.1.50:554/Streaming/Channels/101"
            />
          </label>
          <div className="camera-wizard-grid">
            <label>
              Camera Username (optional)
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="off"
              />
            </label>
            <label>
              Camera Password (stored encrypted)
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="new-password"
              />
            </label>
          </div>
          <label>
            Stream Profile (optional)
            <input
              type="text"
              value={streamProfile}
              onChange={(e) => setStreamProfile(e.target.value)}
              placeholder="mainStream"
            />
          </label>

          <div className="camera-wizard-actions">
            <button type="button" onClick={() => setStep('discover')}>← Back</button>
            <button type="submit" disabled={validateBusy || !rtspUrl.trim()}>
              {validateBusy ? 'Validating stream…' : 'Validate & preview →'}
            </button>
          </div>
        </form>
      )}

      {step === 'confirm' && validation && (
        <form onSubmit={(e) => void handleRegister(e)} className="camera-wizard-panel">
          <div className="camera-wizard-validation">
            <p><strong>Stream verified:</strong> {validation.sanitized_rtsp_url}</p>
            <p>
              Codec: <strong>{validation.codec || 'Detected'}</strong> · Resolution:{' '}
              <strong>{validation.resolution || 'Default (1280x720)'}</strong>
              {validation.fps ? ` · ${validation.fps} fps` : ''}
            </p>
            {validation.preview_jpeg_base64 && (
              <img
                className="camera-wizard-preview"
                src={`data:image/jpeg;base64,${validation.preview_jpeg_base64}`}
                alt="Validated camera preview"
              />
            )}
          </div>

          <div className="camera-wizard-grid">
            <label>
              Camera Name
              <input
                type="text"
                required
                value={cameraName}
                onChange={(e) => setCameraName(e.target.value)}
                placeholder="Shop Entrance"
              />
            </label>
            <label>
              Location / Zone
              <input
                type="text"
                value={location}
                onChange={(e) => setLocation(e.target.value)}
                placeholder="Main Shutter / Cash Counter"
              />
            </label>
          </div>

          <div className="camera-wizard-actions">
            <button type="button" onClick={() => setStep('credentials')}>← Back</button>
            <button type="submit" disabled={registerBusy || !cameraName.trim()}>
              {registerBusy ? 'Registering & updating Frigate…' : 'Register & activate camera'}
            </button>
          </div>
        </form>
      )}
    </section>
  );
};

export default CameraOnboardingWizard;
