import React from 'react';
import * as SecureStore from 'expo-secure-store';
import { fireEvent, render } from '@testing-library/react-native';
import { LanguagePicker, LocalizedText, chooseVoice, getLanguage, setLanguage, speakEmergency, translate } from '../src/localization';

jest.mock('expo-secure-store', () => ({ setItemAsync: jest.fn(async () => undefined), getItemAsync: jest.fn(async () => null) }));

afterEach(async () => { await setLanguage('en'); jest.clearAllMocks(); });

it('switches languages, persists the preference, and translates visible text', async () => {
  const screen = await render(<><LanguagePicker /><LocalizedText>Emergency activated</LocalizedText></>);
  await fireEvent.press(screen.getByRole('radio', { name: 'हिन्दी' }));
  expect(getLanguage()).toBe('hi');
  expect(screen.getByText('आपातकाल सक्रिय किया गया है')).toBeTruthy();
  expect(SecureStore.setItemAsync).toHaveBeenCalledWith('securepulse.language.v1', 'hi');
});

it('falls back to source English for missing phrases instead of rendering a key', () => {
  expect(translate('An untranslated emergency update', 'mr')).toBe('An untranslated emergency update');
});

it('uses a matching voice, falls back to English, and handles devices without voices', async () => {
  const voices = [{ identifier: 'hindi-voice', language: 'hi-IN' }, { identifier: 'english', language: 'en-US' }];
  expect(chooseVoice(voices, 'hi')?.voice.identifier).toBe('hindi-voice');
  expect(chooseVoice([voices[1]!], 'mr')?.language).toBe('en');
  expect(chooseVoice([], 'mr')).toBeNull();
  await expect(speakEmergency('new_assignment', 'mr')).resolves.toBe('unavailable');
});
