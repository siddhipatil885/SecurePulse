import type { ReactNode } from 'react';
import { ShieldCheck } from 'lucide-react';
import type { PropertyAccess } from '../api';
import './Header.css';
import { t, useLanguage } from '../i18n';

interface HeaderProps {
  property?: PropertyAccess;
  online?: boolean;
  children: ReactNode;
}

export default function Header({ property, online, children }: HeaderProps) {
  const [language] = useLanguage();
  return (
    <header className="dashboard-header">
      <div className="header-brand">
        <span className="brand-symbol"><ShieldCheck size={21} aria-hidden="true" /></span>
        <span>SecurePulse</span>
      </div>
      {property && (
        <div className="header-property">
          <h1>{property.name}</h1>
          <p>{property.address || t('Address not provided', language)} · {t(property.role, language)}</p>
        </div>
      )}
      {online !== undefined && (
        <div className={`status-indicator ${online ? 'status-online' : 'status-offline'}`}>
          <span className="status-dot" aria-hidden="true" />
          {t(online ? 'Live updates connected' : 'Live updates disconnected', language)}
        </div>
      )}
      <div className="header-controls">{children}</div>
    </header>
  );
}
