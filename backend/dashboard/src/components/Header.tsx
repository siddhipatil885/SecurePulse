import React from 'react';
import { ShieldCheck, Radio } from 'lucide-react';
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
        <div className="brand-symbol"><ShieldCheck size={25} aria-hidden="true" /></div>
        <div><p className="header-eyebrow">SECUREPULSE</p><h1 className="header-logo">Command center</h1></div>
      </div>
      
      <div className="header-right">
        <div className={`status-indicator ${status.online ? 'status-online' : 'status-offline'}`}>
          <Radio size={16} aria-hidden="true" /><span className="status-dot"></span>
          {t(status.online ? 'Live updates connected' : 'Live updates disconnected', language)}
        </div>
      </div>
    </header>
  );
};

export default Header;
