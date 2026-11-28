import type { SecurityEvent } from "../types";
import "./DataPanels.css";

export default function RecentEvents({
  events,
  onSelect,
}: {
  events: SecurityEvent[];
  onSelect: (event: SecurityEvent) => void;
}) {
  return (
    <div className="data-panel">
      <div className="panel-header">
        <h2 className="panel-title">Recent Events</h2>
      </div>
      <div className="panel-content">
        {!events.length ? (
          <div className="empty-state">No recent security events</div>
        ) : (
          <div className="event-list">
            {events.slice(0, 20).map((event) => (
              <button
                key={event.id}
                className="event-item"
                onClick={() => onSelect(event)}
              >
                <span className="event-time">
                  {new Date(event.timestamp).toLocaleTimeString()}
                </span>
                <span className="event-details">
                  <span className="event-type">{event.type}</span>
                  <span className="event-meta">
                    Camera {event.cameraId} · {event.status}
                    {event.confidence != null &&
                      ` · ${Math.round(event.confidence * 100)}%`}
                  </span>
                </span>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
