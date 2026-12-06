import React, { useState, useEffect, useMemo } from 'react';
import { LayoutDashboard, ClipboardList, Camera as CameraIcon, ShieldCheck } from 'lucide-react';
import SOSPanel from './SOSPanel';
import CameraMonitor from './CameraMonitor';
import SecuritySummary from './SecuritySummary';
import ActiveAlerts from './ActiveAlerts';
import RecentEvents from './RecentEvents';
import CameraStatus from './CameraStatus';
import IncidentWorkspace from './IncidentWorkspace';
import OperatorWorkspace from './OperatorWorkspace';
import CameraOnboardingWizard from './CameraOnboardingWizard';
import MqttInboxPanel from './MqttInboxPanel';
import IncidentReplay from './IncidentReplay';
import PerimeterPolicyEditor from './PerimeterPolicyEditor';
import { dashboardBase, fetchDashboardData, mapTrack, setPropertyCameraEnabled } from '../api';
import type { DashboardData, PropertyAccess } from '../api';
import type { Camera, PersonTrack, SecurityAlert, SecurityEvent, SystemStatus } from '../types';
import './Dashboard.css';
import { t, useLanguage } from '../i18n';
import { linkedProperty, readWorkspace, writeWorkspace } from '../workspaceLocation';
import type { WorkspaceCase, WorkspaceView } from '../workspaceLocation';

/** Keep the selected property's monitoring and incident views current via scoped updates. */
const Dashboard: React.FC<{ property: PropertyAccess; renderHeader: (online: boolean) => React.ReactNode }> = ({ property, renderHeader }) => {
  const [language] = useLanguage();
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [alerts, setAlerts] = useState<SecurityAlert[]>([]);
  const [events, setEvents] = useState<SecurityEvent[]>([]);
  const [tracksByCamera, setTracksByCamera] = useState<Record<string, PersonTrack[]>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [streamConnected, setStreamConnected] = useState(false);
  const [overview, setOverview] = useState<DashboardData['overview']>({ total_incidents: 0, active_incidents: 0, critical_incidents: 0 });
  const [revision, setRevision] = useState(0);
  const [incidentsPaused, setIncidentsPaused] = useState(false);
  const [pausedRevision, setPausedRevision] = useState(0);
  const [{ view, selected }, setDestination] = useState(() => readWorkspace(property.id, property.role));
  const [showOnboarding, setShowOnboarding] = useState(false);
  
  const [primaryCameraId, setPrimaryCameraId] = useState<string | null>(null);

  async function handleToggleCamera(cameraId: string, enabled: boolean) {
    try {
      await setPropertyCameraEnabled(property.id, cameraId, enabled);
      setRevision(value => value + 1);
    } catch (toggleError) {
      setError(toggleError instanceof Error ? toggleError.message : 'Unable to update camera status');
    }
  }

  function handleToggleIncidentsPause() {
    setIncidentsPaused((paused) => {
      if (!paused) {
        setPausedRevision(revision);
        return true;
      }
      setRevision(value => value + 1);
      return false;
    });
  }

  function setView(next: WorkspaceView, incident: WorkspaceCase | null = null) {
    writeWorkspace(property.id, next, incident);
    setDestination({ view: next, selected: incident });
    if (next !== 'monitoring') setShowOnboarding(false);
  }

  function openCameraIncident(id: string) {
    setView('incidents', { source: 'camera', source_id: Number(id) });
  }

  useEffect(() => {
    const followHistory = () => {
      setDestination(readWorkspace(property.id, property.role));
      setShowOnboarding(false);
    };
    if (linkedProperty() === null) {
      const current = readWorkspace(property.id, property.role);
      writeWorkspace(property.id, current.view, current.selected, true);
    }
    followHistory();
    window.addEventListener('popstate', followHistory);
    return () => window.removeEventListener('popstate', followHistory);
  }, [property.id, property.role]);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    fetchDashboardData(property.id, controller.signal, property.role !== 'reporter')
      .then((data) => {
        if (!active) return;
        setCameras(data.cameras);
        setAlerts(data.alerts);
        setEvents(data.events);
        setTracksByCamera(data.tracksByCamera);
        setOverview(data.overview);
        setError(null);
        setPrimaryCameraId((current) => current ?? data.cameras[0]?.id ?? null);
      })
      .catch((requestError: unknown) => {
        if (active) {
          setError(requestError instanceof Error ? requestError.message : 'Unable to load dashboard data');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [property.id, property.role, revision]);

  useEffect(() => {
    let active = true;
    let socket: WebSocket | null = null;
    let reconnect: ReturnType<typeof setTimeout> | undefined;
    let refresh: ReturnType<typeof setTimeout> | undefined;
    const scheduleRefresh = () => {
      if (!active || refresh) return;
      refresh = setTimeout(() => { refresh = undefined; if (active) setRevision(value => value + 1); }, 150);
    };
    const connect = () => {
      if (!active) return;
      const url = new URL(`${dashboardBase}/properties/${property.id}/stream`, window.location.origin);
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      socket = new WebSocket(url);
      socket.onopen = () => { if (active) { setStreamConnected(true); scheduleRefresh(); } };
      socket.onmessage = message => {
        if (!active) return;
        try {
          const payload = JSON.parse(message.data) as { type?: string; property_id?: number; data?: { camera_id: string; tracks: Parameters<typeof mapTrack>[0][] } };
          if (payload.property_id !== property.id) return;
          if (payload.type === 'person_tracks' && payload.data && Array.isArray(payload.data.tracks)) {
            const data = payload.data;
            setTracksByCamera(current => ({ ...current, [String(data.camera_id)]: data.tracks.map(mapTrack) }));
          } else if (payload.type === 'security_event' || payload.type === 'case_updated' || payload.type === 'marshal_location') scheduleRefresh();
        } catch { scheduleRefresh(); }
      };
      socket.onerror = () => { if (active) setStreamConnected(false); };
      socket.onclose = event => {
        if (!active) return;
        setStreamConnected(false); setTracksByCamera({});
        if (event.code === 1008) { scheduleRefresh(); return; }
        reconnect = setTimeout(connect, 3000);
      };
    };
    connect();
    const poll = setInterval(scheduleRefresh, 10000);
    return () => {
      active = false;
      clearInterval(poll); clearTimeout(reconnect); clearTimeout(refresh);
      socket?.close();
    };
  }, [property.id]);

  const primaryCamera = useMemo(() => cameras.find(c => c.id === primaryCameraId) ?? cameras[0], [cameras, primaryCameraId]);

  // The secondary cameras should be the next two in priority, or just the first two available
  // Exclude the primary camera.
  const secondaryCameras = useMemo(() => {
    return cameras.filter(c => c.id !== primaryCamera?.id).slice(0, 2);
  }, [cameras, primaryCamera]);

  const systemStatus: SystemStatus = useMemo(() => ({
    online: !error && streamConnected,
    activeAlerts: overview.active_incidents,
    criticalAlerts: overview.critical_incidents,
    camerasOnline: cameras.filter(c => c.healthStatus === 'online').length,
    totalCameras: cameras.length,
    // This is a count of active anonymous person tracks, not historical events
    // or unique identities. Ended/grace-period tracks are excluded by design.
    peopleDetected: Object.values(tracksByCamera)
      .flat()
      .filter((track) => track.objectType === 'person' && track.state === 'ACTIVE')
      .length
  }), [overview, cameras, error, streamConnected, tracksByCamera]);

  const handleSelectCamera = (cameraId: string) => {
    setPrimaryCameraId(cameraId);
  };

  return <>
    <a className="skip-link" href="#workspace-content">Skip to workspace</a>
    {renderHeader(systemStatus.online)}
    <div className="dashboard-container">
      <aside className="workspace-rail"><span className="rail-label">WORKSPACE</span>
        <nav aria-label="Workspace navigation">
          <button aria-pressed={view === 'monitoring'} onClick={() => setView('monitoring')}><LayoutDashboard size={20} aria-hidden="true" />Overview</button>
          <button aria-pressed={view === 'incidents'} onClick={() => setView('incidents')}><ClipboardList size={20} aria-hidden="true" />Incident desk<span className="rail-count">{overview.total_incidents}</span></button>
          {property.role !== 'reporter' && <button onClick={() => { setView('monitoring'); setShowOnboarding(true); }}><CameraIcon size={20} aria-hidden="true" />Set up cameras</button>}
        </nav><div className="rail-footer"><ShieldCheck size={22} aria-hidden="true" /><strong>Connected response</strong><p>Monitor. Review. Respond.</p></div>
      </aside>
      
      <main className="dashboard-main" id="workspace-content" tabIndex={-1}>
        <div className="workspace-heading"><h2>{view === 'monitoring' ? t('Live monitoring', language) : view === 'mqtt' ? 'MQTT Inbox' : view === 'replay' ? 'Incident Replay' : view === 'perimeter' ? 'Perimeter policy' : 'Incident desk'}</h2></div>
        <nav className="workspace-tabs" aria-label={t('Dashboard views', language)}><button aria-pressed={view === 'monitoring'} onClick={() => setView('monitoring')}>{t('Live monitoring', language)}</button>
          <button aria-pressed={view === 'incidents'} onClick={() => setView('incidents')}>{t('Incidents', language)} ({overview.total_incidents})</button>
          {property.role === 'owner' && (
            <button aria-pressed={view === 'mqtt'} onClick={() => setView('mqtt')}>MQTT Inbox</button>
          )}
          {property.role !== 'reporter' && (
            <button aria-pressed={view === 'replay'} onClick={() => setView('replay')}>Incident Replay</button>
          )}
          {property.role !== 'reporter' && cameras.length > 0 && (
            <button aria-pressed={view === 'perimeter'} onClick={() => setView('perimeter')}>Perimeter policy</button>
          )}
          {property.role !== 'reporter' && (
            <button type="button" onClick={() => { setView('monitoring'); setShowOnboarding((open) => !open); }}>
              {showOnboarding ? t('Hide camera wizard', language) : `+ ${t('Add camera', language)}`}
            </button>
          )}</nav>
        <SecuritySummary status={systemStatus} />
        <SOSPanel key={`sos:${property.id}`} property={property} onChanged={() => setRevision(value => value + 1)} />
        {!streamConnected && <p role="status">{t('Live connection interrupted. Reconnecting; data refreshes automatically.', language)}</p>}
        {view === 'monitoring' && showOnboarding && property.role !== 'reporter' && (
          <CameraOnboardingWizard
            propertyId={property.id}
            propertyName={property.name}
            onRegistered={(cameraId) => {
              setShowOnboarding(false);
              setPrimaryCameraId(cameraId);
              setRevision((value) => value + 1);
            }}
            onClose={() => setShowOnboarding(false)}
          />
        )}
        {view === 'incidents' && <>
          <section className="incident-panel" aria-label="Incident feed controls" style={{ display: 'flex', gap: '0.75rem', alignItems: 'center', flexWrap: 'wrap', marginBottom: '0.75rem' }}>
            <button type="button" aria-pressed={incidentsPaused} onClick={handleToggleIncidentsPause}>
              {incidentsPaused ? 'Resume incidents feed' : 'Pause incidents feed'}
            </button>
            {property.role !== 'reporter' && primaryCamera && (
              <button
                type="button"
                onClick={() => void handleToggleCamera(primaryCamera.id, primaryCamera.status !== 'enabled')}
              >
                {primaryCamera.status === 'enabled' ? `Shut ${primaryCamera.name} off` : `Turn ${primaryCamera.name} on`}
              </button>
            )}
            {incidentsPaused && <span role="status">Incidents feed paused; live updates will resume when unpaused.</span>}
          </section>
          {property.role === 'reporter'
            ? <IncidentWorkspace property={property} selected={selected ? String(selected.source_id) : null} onSelect={id => id ? openCameraIncident(id) : setView('incidents')} refreshVersion={incidentsPaused ? pausedRevision : revision} onChanged={() => setRevision(value => value + 1)} />
            : <OperatorWorkspace propertyId={property.id} selected={selected} onSelect={incident => setView('incidents', incident)} refreshVersion={incidentsPaused ? pausedRevision : revision} onChanged={() => setRevision(value => value + 1)} />}
        </>}
        {view === 'mqtt' && property.role === 'owner' && (
          <MqttInboxPanel key={`mqtt:${property.id}`} propertyId={property.id} />
        )}
        {view === 'replay' && property.role !== 'reporter' && (
          <IncidentReplay key={`replay:${property.id}`} propertyId={property.id} cameras={cameras} />
        )}
        {view === 'perimeter' && property.role !== 'reporter' && primaryCamera && (
          <><section className="incident-panel"><label htmlFor="perimeter-camera">Camera for perimeter policy</label>
            <select id="perimeter-camera" value={primaryCamera.id} onChange={event => handleSelectCamera(event.target.value)}>
              {cameras.map(camera => <option key={camera.id} value={camera.id}>{camera.name}</option>)}
            </select></section>
            <PerimeterPolicyEditor key={`${property.id}:${primaryCamera.id}`} propertyId={property.id} camera={primaryCamera} /></>
        )}
        {view === 'perimeter' && !primaryCamera && <section className="incident-panel">
          {loading ? <p role="status">Loading cameras…</p> : error ? <>
            <p role="alert">Unable to load cameras. {error}</p>
            <button onClick={() => { setLoading(true); setRevision(value => value + 1); }}>Retry cameras</button>
          </> : <><p>Add a camera before configuring its perimeter policy.</p>
            <button onClick={() => { setView('monitoring'); setShowOnboarding(true); }}>Set up a camera</button></>}
        </section>}
        {view === 'monitoring' && <>
        {loading && <div className="empty-state">{t('Loading dashboard data...', language)}</div>}
        {error && <div className="empty-state" role="alert">Unable to load dashboard data: {error}
          <button onClick={() => { setLoading(true); setRevision(value => value + 1); }}>Retry dashboard</button></div>}
        {!loading && !error && !primaryCamera && (
          <div className="empty-state">
            {t('No cameras are configured.', language)}
            {property.role !== 'reporter' && (
              <button type="button" onClick={() => setShowOnboarding(true)}>Add your first camera</button>
            )}
          </div>
        )}
        {!loading && !error && primaryCamera && (
          <div className="monitor-layout">
        <div className="dashboard-center-section">
          <CameraMonitor 
            propertyId={property.id}
            primaryCamera={primaryCamera} 
            secondaryCameras={secondaryCameras} 
            onSelectCamera={handleSelectCamera}
            tracksByCamera={tracksByCamera}
            canManageCamera={property.role !== 'reporter'}
            onToggleCamera={handleToggleCamera}
          />
        </div>
        
        <div className="dashboard-right-sidebar">
          <ActiveAlerts alerts={alerts} onSelect={openCameraIncident} />
          <RecentEvents events={events} onSelect={openCameraIncident} />
          <CameraStatus cameras={cameras} />
        </div>
          </div>
        )}
        </>}
      </main>
    </div>
  </>;
};

export default Dashboard;
