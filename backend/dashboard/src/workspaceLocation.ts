import type { CaseSource } from './cases';

export type WorkspaceView = 'monitoring' | 'incidents' | 'mqtt' | 'replay' | 'perimeter';
export type WorkspaceCase = { source: CaseSource; source_id: number };

function positiveId(value: string | null): number | null {
  if (!value || !/^[1-9]\d*$/.test(value)) return null;
  const id = Number(value);
  return Number.isSafeInteger(id) ? id : null;
}

export function linkedProperty() {
  return positiveId(new URLSearchParams(window.location.search).get('property'));
}

export function readWorkspace(propertyId: number, role: string) {
  const query = new URLSearchParams(window.location.search);
  const target = positiveId(query.get('property'));
  let view: WorkspaceView = 'monitoring';
  let selected: WorkspaceCase | null = null;
  if (target !== null && target !== propertyId) return { view, selected };
  const requested = query.get('view');
  if (requested === 'incidents' || (requested === 'mqtt' && role === 'owner') ||
      ((requested === 'replay' || requested === 'perimeter') && role !== 'reporter')) view = requested;
  const source = query.get('source');
  const id = positiveId(query.get('incident'));
  if (view === 'incidents' && id && (source === 'camera' || (source === 'reporter' && role !== 'reporter'))) {
    selected = { source, source_id: id };
  }
  return { view, selected };
}

export function writeWorkspace(propertyId: number, view: WorkspaceView = 'monitoring', selected: WorkspaceCase | null = null, replace = false) {
  const url = new URL(window.location.href);
  url.searchParams.set('property', String(propertyId));
  url.searchParams.set('view', view);
  url.searchParams.delete('source');
  url.searchParams.delete('incident');
  if (view === 'incidents' && selected) {
    url.searchParams.set('source', selected.source);
    url.searchParams.set('incident', String(selected.source_id));
  }
  url.hash = '';
  if (url.href !== window.location.href) {
    if (replace) window.history.replaceState(null, '', url);
    else window.history.pushState(null, '', url);
  }
}
