import React from 'react';
import { render, fireEvent, waitFor } from '@testing-library/react-native';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CamerasScreen } from '../src/screens/CamerasScreen';
import { AlertDetailScreen } from '../src/screens/DetailScreens';
import { ReportScreen } from '../src/screens/ReportScreen';

const mockCamera = { id: 1, property_id: 1, name: 'Front gate', location: 'Front entrance', enabled: true, connection_status: 'offline', status_observed_at: '2026-10-25T00:00:00Z' };
const mockEvent = { id: 1, camera_id: 1, property_id: 1, event_type: 'INTRUSION', status: 'OPEN', severity: 'HIGH', timestamp: '2026-10-25T00:00:00Z', can_verify: true, camera_name: 'Front gate', property_name: 'Home' };
const mockFalseAlarm = jest.fn(); const mockReport = jest.fn(); const mockSetData = jest.fn();
let mockPending = false;
jest.mock('expo-router', () => ({ router: { push: jest.fn(), replace: jest.fn() }, useLocalSearchParams: () => ({ id: '1', eventId: '1' }) }));
jest.mock('expo-crypto', () => ({ randomUUID: () => 'a5c10c70-470f-4f10-94fe-bf59e0a178aa' }));
jest.mock('../src/auth/AuthProvider', () => ({
  useAuth: () => ({ propertyId: 1, online: true, state: { profile: { id: 1, properties: [{ id: 1, name: 'Home', role: 'owner' }] } } }),
  api: { falseAlarm: (...args: unknown[]) => mockFalseAlarm(...args), report: (...args: unknown[]) => mockReport(...args) },
  queryClient: { setQueryData: (...args: unknown[]) => mockSetData(...args), invalidateQueries: jest.fn() },
  session: { snapshot: () => ({ profile: { id: 1 } }) },
}));
jest.mock('../src/api/queries', () => ({
  useCameras: () => ({ data: mockPending ? undefined : [mockCamera], isPending: mockPending, isError: false, fetchStatus: 'fetching', refetch: jest.fn() }),
  useDetail: () => ({ data: mockEvent, isPending: false, isError: false, fetchStatus: 'idle', refetch: jest.fn() }),
}));
jest.mock('../src/components/Screen', () => ({ Screen: ({ children }: React.PropsWithChildren) => <>{children}</> }));
jest.mock('../src/components/LiveCamera', () => ({ LiveCamera: () => null }));
jest.mock('../src/components/EventMedia', () => ({ EventMedia: () => null }));
function mount(component: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: 0 }, mutations: { retry: false, gcTime: 0 } } });
  return render(component, { wrapper: ({ children }: React.PropsWithChildren) => <QueryClientProvider client={client}>{children}</QueryClientProvider> });
}
beforeEach(() => { jest.clearAllMocks(); mockPending = false; });
it('renders loading and the offline status delivered by the backend', () => {
  mockPending = true; const view = mount(<CamerasScreen />);
  expect(view.getByLabelText('Loading')).toBeTruthy();
  mockPending = false; view.rerender(<CamerasScreen />);
  expect(view.getByText(/offline/)).toBeTruthy(); expect(view.getByText('Front gate')).toBeTruthy();
});
it('requires explicit false-alarm confirmation and uses the server result', async () => {
  const result = { ...mockEvent, status: 'DISMISSED', can_verify: false };
  mockFalseAlarm.mockResolvedValue(result);
  const view = mount(<AlertDetailScreen />);
  fireEvent.press(view.getByText('False alarm')); expect(mockFalseAlarm).not.toHaveBeenCalled();
  fireEvent.press(view.getByText('Confirm false alarm'));
  await waitFor(() => expect(mockSetData).toHaveBeenCalledWith(['event', 1, 1, 1], result));
});
it('submits explicit incident details and displays the confirmed server ID', async () => {
  mockReport.mockResolvedValue({ incident_id: 74, status: 'CONFIRMED', confirmed_at: '2026-10-25T00:00:00Z', dispatch_status: 'not_dispatched' });
  const view = mount(<ReportScreen />);
  fireEvent.changeText(view.getByLabelText('Incident description'), 'I saw an intruder enter the locked door');
  fireEvent.changeText(view.getByLabelText('Incident location'), 'Front entrance');
  fireEvent(view.getByLabelText('Confirm incident details'), 'valueChange', true);
  expect(mockReport).not.toHaveBeenCalled();
  fireEvent.press(view.getByText('Confirm and submit incident'));
  await waitFor(() => expect(view.getByText('Incident #74')).toBeTruthy());
  expect(mockReport).toHaveBeenCalledWith(1, expect.objectContaining({ event_id: 1, camera_id: 1, confirmed: true, location: 'Front entrance' }));
});
