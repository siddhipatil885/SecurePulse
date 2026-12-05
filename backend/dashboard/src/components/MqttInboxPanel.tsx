import React, { useEffect, useState } from 'react';
import {
  fetchPropertyMqttInbox,
  fetchPropertyMqttMetrics,
  replayAllPropertyMqttDeadLetters,
  replayPropertyMqttDeadLetter,
} from '../api';
import type { MqttInboxPage, MqttInboxStatus, MqttMetricsResponse } from '../api';
import './MqttInboxPanel.css';

const STATUS_OPTIONS: Array<{ value: '' | MqttInboxStatus; label: string }> = [
  { value: '', label: 'All statuses' },
  { value: 'DEAD_LETTER', label: 'Dead letter' },
  { value: 'PENDING', label: 'Pending' },
  { value: 'PROCESSING', label: 'Processing' },
  { value: 'RETRY_SCHEDULED', label: 'Retry scheduled' },
  { value: 'PROCESSED', label: 'Processed' },
  { value: 'DUPLICATE', label: 'Duplicate' },
];

function formatTimestamp(value: string | null): string {
  if (!value) return 'Unavailable';
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? new Date(parsed).toLocaleString() : value;
}

/** Owner-only MQTT reliability metrics, inbox inspection, and dead-letter replay panel. */
export const MqttInboxPanel: React.FC<{ propertyId: number }> = ({ propertyId }) => {
  const [statusFilter, setStatusFilter] = useState<'' | MqttInboxStatus>('');
  const [cameraFilter, setCameraFilter] = useState('');
  const [appliedCamera, setAppliedCamera] = useState('');
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);

  const [metricsData, setMetricsData] = useState<MqttMetricsResponse | null>(null);
  const [inboxPage, setInboxPage] = useState<MqttInboxPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');

  const [replayingId, setReplayingId] = useState<number | null>(null);
  const [bulkConfirmOpen, setBulkConfirmOpen] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [actionStatus, setActionStatus] = useState('');
  const [actionError, setActionError] = useState('');

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    Promise.all([
      fetchPropertyMqttMetrics(propertyId, controller.signal),
      fetchPropertyMqttInbox(
        propertyId,
        {
          status: statusFilter,
          camera_name: appliedCamera || undefined,
          page,
          page_size: 20,
        },
        controller.signal,
      ),
    ])
      .then(([metricsResult, inboxResult]) => {
        if (!active) return;
        setMetricsData(metricsResult);
        setInboxPage(inboxResult);
        setLoadError('');
      })
      .catch((error: unknown) => {
        if (!active || controller.signal.aborted) return;
        setLoadError(
          error instanceof Error ? error.message : 'Unable to load MQTT inbox data.',
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [propertyId, statusFilter, appliedCamera, page, revision]);

  const counts = metricsData?.inbox_counts ?? {};
  const metrics = metricsData?.metrics ?? {};
  const deadLetterCount = counts.DEAD_LETTER ?? 0;
  const totalItems = inboxPage?.total ?? 0;
  const pageSize = inboxPage?.page_size ?? 20;
  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
  const actionBusy = bulkBusy || replayingId !== null;

  const triggerRefresh = () => {
    setLoading(true);
    setRevision((value) => value + 1);
  };

  const handleSingleReplay = async (inboxId: number) => {
    if (actionBusy) return;
    setReplayingId(inboxId);
    setActionStatus('');
    setActionError('');
    try {
      const response = await replayPropertyMqttDeadLetter(propertyId, inboxId);
      setActionStatus(response.message || `Event #${inboxId} scheduled for replay.`);
      triggerRefresh();
    } catch (error: unknown) {
      setActionError(
        error instanceof Error ? error.message : `Failed to replay event #${inboxId}.`,
      );
    } finally {
      setReplayingId(null);
    }
  };

  const handleBulkReplay = async () => {
    if (actionBusy) return;
    setBulkBusy(true);
    setActionStatus('');
    setActionError('');
    try {
      const response = await replayAllPropertyMqttDeadLetters(propertyId);
      setActionStatus(
        `Scheduled ${response.replayed_count} dead-letter event(s) for replay.`,
      );
      setBulkConfirmOpen(false);
      setPage(1);
      triggerRefresh();
    } catch (error: unknown) {
      setActionError(
        error instanceof Error ? error.message : 'Failed to replay dead-letter events.',
      );
    } finally {
      setBulkBusy(false);
    }
  };

  return (
    <section className="incident-panel mqtt-panel" aria-label="MQTT Inbox and Dead-Letter Queue">
      <div className="mqtt-panel-header">
        <div>
          <h2>MQTT Reliability &amp; Dead-Letter Queue</h2>
          <p>
            Monitor durable event ingestion, backlog counts, and replay dead-lettered detections for this property.
          </p>
        </div>
        <div className="mqtt-filters">
          <button type="button" disabled={loading} onClick={triggerRefresh}>
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
          <button
            type="button"
            disabled={actionBusy || deadLetterCount === 0}
            onClick={() => {
              setActionStatus('');
              setActionError('');
              setBulkConfirmOpen(true);
            }}
          >
            Replay all dead letters ({deadLetterCount})
          </button>
        </div>
      </div>

      {metricsData && metricsData.status !== 'active' && (
        <p role="status">MQTT inbox service status: {metricsData.status}</p>
      )}

      {bulkConfirmOpen && (
        <div className="mqtt-confirm-bar" role="region" aria-label="Confirm bulk replay">
          <span>
            Confirm replay of {deadLetterCount} dead-letter event(s) for this property?
          </span>
          <button type="button" disabled={actionBusy} onClick={() => void handleBulkReplay()}>
            {bulkBusy ? 'Replaying…' : 'Confirm bulk replay'}
          </button>
          <button
            type="button"
            disabled={actionBusy}
            onClick={() => setBulkConfirmOpen(false)}
          >
            Cancel
          </button>
        </div>
      )}

      {actionStatus && <p role="status">{actionStatus}</p>}
      {actionError && <p role="alert">{actionError}</p>}

      <div className="mqtt-metrics-grid" aria-label="MQTT reliability summary">
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Pending</span>
          <span className="mqtt-metric-value">{counts.PENDING ?? 0}</span>
        </div>
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Processing</span>
          <span className="mqtt-metric-value">{counts.PROCESSING ?? 0}</span>
        </div>
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Retry scheduled</span>
          <span className="mqtt-metric-value">{counts.RETRY_SCHEDULED ?? 0}</span>
        </div>
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Dead letter</span>
          <span className="mqtt-metric-value">{deadLetterCount}</span>
        </div>
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Failed processing</span>
          <span className="mqtt-metric-value">{metrics.messages_failed ?? 0}</span>
        </div>
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Persisted / Processed</span>
          <span className="mqtt-metric-value">
            {metrics.messages_persisted ?? 0} / {metrics.messages_processed ?? 0}
          </span>
        </div>
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Duplicates</span>
          <span className="mqtt-metric-value">{metrics.messages_duplicate ?? '—'}</span>
        </div>
        <div className="mqtt-metric-card">
          <span className="mqtt-metric-label">Avg ingest / proc (ms)</span>
          <span className="mqtt-metric-value">
            {metrics.average_ingestion_latency_ms ?? '—'} / {metrics.average_processing_latency_ms ?? 0}
          </span>
        </div>
      </div>

      <form
        className="mqtt-filters"
        aria-label="Filter MQTT inbox"
        onSubmit={(event) => {
          event.preventDefault();
          setPage(1);
          setLoading(true);
          setAppliedCamera(cameraFilter.trim());
        }}
      >
        <label>
          Status
          <select
            aria-label="Inbox status filter"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value as '' | MqttInboxStatus);
              setPage(1);
              setLoading(true);
            }}
          >
            {STATUS_OPTIONS.map((opt) => (
              <option key={opt.value || 'ALL'} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Camera
          <input
            aria-label="Camera name filter"
            type="text"
            placeholder="e.g. front_door"
            value={cameraFilter}
            onChange={(event) => setCameraFilter(event.target.value)}
          />
        </label>
        <button type="submit">Apply filter</button>
      </form>

      {loading && !inboxPage && <p role="status">Loading MQTT inbox events…</p>}
      {loadError && (
        <div role="alert">
          Unable to load MQTT inbox: {loadError}{' '}
          <button type="button" onClick={triggerRefresh}>
            Retry
          </button>
        </div>
      )}

      {!loading && !loadError && inboxPage && inboxPage.items.length === 0 && (
        <p className="empty-state">No MQTT inbox events match the current filters.</p>
      )}

      {inboxPage && inboxPage.items.length > 0 && (
        <div className="mqtt-table-wrap">
          <table className="mqtt-table" aria-label="MQTT inbox events">
            <thead>
              <tr>
                <th>ID / Event</th>
                <th>Camera</th>
                <th>Topic</th>
                <th>Status</th>
                <th>Received</th>
                <th>Retries</th>
                <th>Error details</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {inboxPage.items.map((item) => (
                <tr key={item.id}>
                  <td>
                    #{item.id}
                    <div>
                      <small>{item.source_event_id} ({item.event_phase})</small>
                    </div>
                  </td>
                  <td>{item.camera_name}</td>
                  <td>{item.topic}</td>
                  <td>{item.status}</td>
                  <td>{formatTimestamp(item.received_at)}</td>
                  <td>
                    {item.retry_count} / {item.max_retries}
                  </td>
                  <td className="mqtt-error-detail">
                    {item.error_reason ? (
                      <>
                        <strong>{item.error_reason}</strong>
                        {item.last_error ? <div>{item.last_error}</div> : null}
                      </>
                    ) : (
                      '—'
                    )}
                  </td>
                  <td>
                    {item.status === 'DEAD_LETTER' ? (
                      <button
                        type="button"
                        disabled={actionBusy}
                        onClick={() => void handleSingleReplay(item.id)}
                      >
                        {replayingId === item.id ? 'Replaying…' : 'Replay'}
                      </button>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="mqtt-pagination">
        <span>
          Page {page} of {totalPages} ({totalItems} total)
        </span>
        <div className="mqtt-filters">
          <button
            type="button"
            disabled={page <= 1 || loading}
            onClick={() => {
              setLoading(true);
              setPage((value) => Math.max(1, value - 1));
            }}
          >
            Previous page
          </button>
          <button
            type="button"
            disabled={page >= totalPages || loading}
            onClick={() => {
              setLoading(true);
              setPage((value) => value + 1);
            }}
          >
            Next page
          </button>
        </div>
      </div>
    </section>
  );
};

export default MqttInboxPanel;
