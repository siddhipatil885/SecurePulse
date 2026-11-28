import React from 'react';
import type { SystemStatus } from '../types';
import './Header.css';
import type { View } from './Dashboard';

interface HeaderProps {
  status: SystemStatus;
  view: View;
  onNavigate: (view: View) => void;
  onSignOut: () => void;
}

const Header: React.FC<HeaderProps> = ({ status, view, onNavigate, onSignOut }) => {
  return (
    <header className="header">
      <div className="header-left">
        <h1 className="header-logo">EDI SecurePulse</h1>
        <nav className="header-nav">
          {(['Dashboard', 'Cameras', 'Events', 'Alerts'] as View[]).map(item => <button key={item} className={`nav-item ${view === item ? 'active' : ''}`} aria-current={view === item ? 'page' : undefined} onClick={() => onNavigate(item)}>{item}</button>)}
        </nav>
      </div>
      
      <div className="header-right">
        <div className={`status-indicator ${status.online ? 'status-online' : 'status-offline'}`}>
          <span className="status-dot"></span>
          {status.online ? 'System Online' : 'System Offline'}
        </div>
        <button onClick={onSignOut}>Disconnect</button>
        <a href="?mode=marshal">Responder portal</a>
      </div>
    </header>
  );
};

export default Header;
