import React from 'react';
import { fireEvent, render } from '@testing-library/react-native';
import { router } from 'expo-router';
import { BottomNavigation } from '../src/components/BottomNavigation';

jest.mock('expo-router', () => ({
  router: { navigate: jest.fn() }, usePathname: () => '/cameras/42',
}));
jest.mock('react-native-safe-area-context', () => ({
  useSafeAreaInsets: () => ({ top: 44, bottom: 34, left: 0, right: 0 }),
}));

it('keeps camera detail within Cameras and navigates to each workspace destination', async () => {
  const screen = await render(<BottomNavigation />);
  expect(screen.getByRole('button', { name: 'Cameras', selected: true })).toBeTruthy();
  for (const [label, path] of [['Overview', '/'], ['Alerts', '/alerts'], ['Cameras', '/cameras'], ['Account', '/profile']] as const) {
    await fireEvent.press(screen.getByLabelText(label));
    expect(router.navigate).toHaveBeenLastCalledWith(path);
  }
});
