import React from 'react';
import type { SystemStatus } from '../types';
import './Header.css';
import { t, useLanguage } from '../i18n';

interface HeaderProps {
  status: SystemStatus;
}

const Header: React.FC<HeaderProps> = ({ status }) => {
  const [language] = useLanguage();
  return (
    <header className="header">
      <div className="header-left">
        <h1 className="header-logo">EDI SecurePulse</h1>
      </div>
      
      <div className="header-right">
        <div className={`status-indicator ${status.online ? 'status-online' : 'status-offline'}`}>
          <span className="status-dot"></span>
          {t(status.online ? 'Live updates connected' : 'Live updates disconnected', language)}
        </div>
      </div>
    </header>
  );
};

export default Header;
