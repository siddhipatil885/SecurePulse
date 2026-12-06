import { Menu } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import type { Profile } from '../api';
import { t, useLanguage } from '../i18n';

type AccountMenuProps = {
  profile: Profile;
  property?: Profile['properties'][number];
  loggingOut: boolean;
  onSelectProperty: (id: number) => void;
  onAddProperty: () => void;
  onEditProperty: () => void;
  onLogout: () => void;
};

export function AccountMenu({ profile, property, loggingOut, onSelectProperty, onAddProperty, onEditProperty, onLogout }: AccountMenuProps) {
  const [language] = useLanguage();
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const dismissOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', dismissOutside);
    return () => document.removeEventListener('pointerdown', dismissOutside);
  }, [open]);

  function closeAndRestoreFocus() {
    setOpen(false);
    trigger.current?.focus();
  }

  return <div className="account-menu" ref={wrapper}
    onBlur={event => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
    }}
    onKeyDown={event => {
      if (open && event.key === 'Escape' && !event.defaultPrevented) {
        event.preventDefault();
        closeAndRestoreFocus();
      }
    }}>
    <button ref={trigger} type="button" className="account-menu-trigger" aria-label={t('Account menu', language)}
      aria-expanded={open} aria-controls={panelId} onClick={event => {
        if (!open) event.currentTarget.focus();
        setOpen(!open);
      }}>
      <Menu size={22} aria-hidden="true" />
    </button>
    <div className="account-menu-panel" id={panelId} hidden={!open}>
      <div className="account-menu-identity">
        <strong>{profile.name}</strong>
        <span className="account-email">{profile.email}</span>
      </div>
      {property && <label>
        {t('Property', language)}
        <select aria-label={t('Select property', language)} value={property.id} onChange={event => {
          onSelectProperty(Number(event.target.value));
          closeAndRestoreFocus();
        }}>
          {profile.properties.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>}
      <button type="button" onClick={() => { onAddProperty(); closeAndRestoreFocus(); }}>{t('Add property', language)}</button>
      {property?.role === 'owner' && <button type="button" onClick={() => { onEditProperty(); closeAndRestoreFocus(); }}>{t('Edit shop location', language)}</button>}
      <button type="button" disabled={loggingOut} onClick={onLogout}>{t(loggingOut ? 'Signing out…' : 'Sign out', language)}</button>
    </div>
  </div>;
}
