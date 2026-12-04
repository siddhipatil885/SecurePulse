import { createElement, Fragment, useEffect, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Platform, Pressable, Text, TextInput, View, type TextInputProps, type TextProps } from 'react-native';
import * as SecureStore from 'expo-secure-store';

export type Language = 'en' | 'hi' | 'mr';
const KEY = 'securepulse.language.v1';
const listeners = new Set<() => void>();
let language: Language = 'en';
let hydrated = false;
const dictionaries: Record<Exclude<Language, 'en'>, Record<string, string>> = {
  hi: {
    'Welcome back': 'वापसी पर स्वागत है', 'Sign in': 'साइन इन करें', 'Signing in…': 'साइन इन हो रहा है…',
    'Restore saved session': 'सहेजा गया सत्र वापस पाएँ', 'Forgot password or verify email': 'पासवर्ड भूल गए या ईमेल सत्यापित करें',
    'Email': 'ईमेल', 'Password': 'पासवर्ड', 'Settings': 'सेटिंग्स', 'Profile and properties': 'प्रोफ़ाइल और संपत्तियाँ',
    'Your security overview': 'आपकी सुरक्षा का सारांश', 'Report incident': 'घटना की रिपोर्ट करें', 'Alerts': 'अलर्ट',
    'My incident reports': 'मेरी घटना रिपोर्ट', 'Cameras': 'कैमरे', 'Recent security alerts': 'हाल के सुरक्षा अलर्ट',
    'Refresh overview': 'सारांश रीफ़्रेश करें', 'Emergency SOS': 'आपातकालीन SOS', 'Emergency activated': 'आपातकाल सक्रिय किया गया है',
    'Emergency cancelled': 'आपातकाल रद्द किया गया है', 'Activate emergency SOS': 'आपातकालीन SOS सक्रिय करें',
    'Hold to request help': 'मदद के लिए दबाकर रखें', 'Sending emergency…': 'आपातकाल भेजा जा रहा है…',
    'Emergency submitted': 'आपातकाल भेज दिया गया है', 'Retry emergency submission': 'आपातकाल भेजने का फिर प्रयास करें',
    'Cancel emergency': 'आपातकाल रद्द करें', 'Marshal response': 'मार्शल की प्रतिक्रिया', 'New assignment': 'नया आपातकालीन कार्य',
    'New response requested': 'नई प्रतिक्रिया का अनुरोध', 'Assignment accepted': 'कार्य स्वीकार किया गया',
    'Proceed to incident location': 'घटना स्थल पर जाएँ', 'Marshal arrived': 'मार्शल पहुँच गया है',
    'Investigation started': 'जाँच शुरू की गई', 'Evidence submitted': 'साक्ष्य जमा किए गए',
    'Incident resolved': 'घटना का समाधान हो गया है', 'Emergency activated.': 'आपातकाल सक्रिय किया गया है।',
    'New assignment. Proceed to incident location.': 'नया आपातकालीन कार्य। घटना स्थल पर जाएँ।',
    'Assignment accepted.': 'कार्य स्वीकार किया गया।', 'Marshal arrived at the incident location.': 'मार्शल घटना स्थल पर पहुँच गया है।',
    'Investigation started.': 'जाँच शुरू की गई।', 'Evidence submitted.': 'साक्ष्य जमा किए गए।',
    'Incident resolved.': 'घटना का समाधान हो गया है।', 'Emergency cancelled.': 'आपातकाल रद्द किया गया है।',
    'Incident report': 'घटना रिपोर्ट', 'Describe what happened': 'क्या हुआ, बताएँ', 'Add photos or video': 'फ़ोटो या वीडियो जोड़ें',
    'Submit report': 'रिपोर्ट भेजें', 'Submitting…': 'भेजा जा रहा है…', 'Incident details': 'घटना का विवरण',
    'Incident history': 'घटना का इतिहास', 'Evidence': 'साक्ष्य', 'Upload evidence': 'साक्ष्य अपलोड करें',
    'Choose photo or video': 'फ़ोटो या वीडियो चुनें', 'Retry upload': 'अपलोड फिर से करें', 'Remove': 'हटाएँ',
    'No evidence has been attached.': 'कोई साक्ष्य नहीं जोड़ा गया है।', 'Supervisor review': 'पर्यवेक्षक की समीक्षा',
    'Response accepted': 'प्रतिक्रिया स्वीकार की गई', 'Response:': 'प्रतिक्रिया:', 'Live responder location': 'मार्शल की वर्तमान लोकेशन',
    'Tracking active': 'लोकेशन साझा हो रही है', 'Location stale · waiting for the next update': 'लोकेशन पुरानी है · अगले अपडेट की प्रतीक्षा है',
    'Reported as moving': 'लोकेशन के अनुसार आगे बढ़ रहे हैं', 'Reported as stationary': 'लोकेशन के अनुसार स्थिर हैं',
    'Movement unknown': 'चलने की स्थिति उपलब्ध नहीं', 'ETA unavailable because this GPS fix is too imprecise.': 'GPS लोकेशन पर्याप्त सटीक नहीं है, इसलिए पहुँचने का समय उपलब्ध नहीं है।',
    'Notification preferences': 'सूचना प्राथमिकताएँ', 'Security alerts': 'सुरक्षा अलर्ट', 'My incident updates': 'मेरी घटना के अपडेट',
    'Responder updates': 'मार्शल के अपडेट', 'Connected server': 'जुड़ा हुआ सर्वर', 'Language': 'भाषा',
    'English': 'अंग्रेज़ी', 'Hindi': 'हिन्दी', 'Marathi': 'मराठी', 'Save': 'सहेजें', 'Cancel': 'रद्द करें',
    'Choose language': 'भाषा चुनें', 'Spoken announcement started': 'आवाज़ में सूचना शुरू हुई', 'Speech is unavailable for this language on this device.': 'इस डिवाइस पर इस भाषा की आवाज़ उपलब्ध नहीं है।',
    'Could not synchronize this language preference.': 'भाषा प्राथमिकता सहेजी नहीं जा सकी।',
    'Speak emergency instruction': 'आपातकालीन निर्देश सुनें',
    'Retry': 'फिर प्रयास करें', 'Close': 'बंद करें', 'Sign out': 'साइन आउट करें', 'Send': 'भेजें',
    'Location permission was denied. Enter the incident address instead.': 'लोकेशन की अनुमति नहीं मिली। इसके बजाय घटना का पता दर्ज करें।',
  },
  mr: {
    'Welcome back': 'पुन्हा स्वागत आहे', 'Sign in': 'साइन इन करा', 'Signing in…': 'साइन इन होत आहे…',
    'Restore saved session': 'जतन केलेले सत्र पुनर्संचयित करा', 'Forgot password or verify email': 'पासवर्ड विसरलात किंवा ईमेलची पडताळणी करा',
    'Email': 'ईमेल', 'Password': 'पासवर्ड', 'Settings': 'सेटिंग्ज', 'Profile and properties': 'प्रोफाइल आणि मालमत्ता',
    'Your security overview': 'तुमच्या सुरक्षेचा आढावा', 'Report incident': 'घटनेची नोंद करा', 'Alerts': 'सूचना',
    'My incident reports': 'माझ्या घटना नोंदी', 'Cameras': 'कॅमेरे', 'Recent security alerts': 'अलीकडील सुरक्षा सूचना',
    'Refresh overview': 'आढावा अद्ययावत करा', 'Emergency SOS': 'आपत्कालीन SOS', 'Emergency activated': 'आपत्काल सुरू केले आहे',
    'Emergency cancelled': 'आपत्काल रद्द केला आहे', 'Activate emergency SOS': 'आपत्कालीन SOS सुरू करा',
    'Hold to request help': 'मदतीसाठी दाबून ठेवा', 'Sending emergency…': 'आपत्काल पाठवत आहे…',
    'Emergency submitted': 'आपत्काल पाठवला आहे', 'Retry emergency submission': 'आपत्काल पुन्हा पाठवा',
    'Cancel emergency': 'आपत्काल रद्द करा', 'Marshal response': 'मार्शलचा प्रतिसाद', 'New assignment': 'नवीन आपत्कालीन काम',
    'New response requested': 'नवीन प्रतिसादाची विनंती', 'Assignment accepted': 'काम स्वीकारले',
    'Proceed to incident location': 'घटनास्थळी जा', 'Marshal arrived': 'मार्शल घटनास्थळी पोहोचले आहेत',
    'Investigation started': 'तपास सुरू झाला', 'Evidence submitted': 'पुरावा सादर केला',
    'Incident resolved': 'घटना सोडवली गेली आहे', 'Emergency activated.': 'आपत्काल सुरू केले आहे.',
    'New assignment. Proceed to incident location.': 'नवीन आपत्कालीन काम. घटनास्थळी जा.',
    'Assignment accepted.': 'काम स्वीकारले.', 'Marshal arrived at the incident location.': 'मार्शल घटनास्थळी पोहोचले आहेत.',
    'Investigation started.': 'तपास सुरू झाला.', 'Evidence submitted.': 'पुरावा सादर केला.',
    'Incident resolved.': 'घटना सोडवली गेली आहे.', 'Emergency cancelled.': 'आपत्काल रद्द केला आहे.',
    'Incident report': 'घटना नोंद', 'Describe what happened': 'काय घडले ते सांगा', 'Add photos or video': 'फोटो किंवा व्हिडिओ जोडा',
    'Submit report': 'नोंद पाठवा', 'Submitting…': 'पाठवत आहे…', 'Incident details': 'घटनेचा तपशील',
    'Incident history': 'घटनेचा इतिहास', 'Evidence': 'पुरावा', 'Upload evidence': 'पुरावा अपलोड करा',
    'Choose photo or video': 'फोटो किंवा व्हिडिओ निवडा', 'Retry upload': 'अपलोड पुन्हा करा', 'Remove': 'काढा',
    'No evidence has been attached.': 'कोणताही पुरावा जोडलेला नाही.', 'Supervisor review': 'पर्यवेक्षकाचे पुनरावलोकन',
    'Response accepted': 'प्रतिसाद स्वीकारला', 'Response:': 'प्रतिसाद:', 'Live responder location': 'मार्शलचे सध्याचे स्थान',
    'Tracking active': 'स्थान शेअर होत आहे', 'Location stale · waiting for the next update': 'स्थान जुने आहे · पुढील अपडेटची प्रतीक्षा',
    'Reported as moving': 'स्थानानुसार हालचाल सुरू आहे', 'Reported as stationary': 'स्थानानुसार स्थिर आहेत',
    'Movement unknown': 'हालचालीची स्थिती उपलब्ध नाही', 'ETA unavailable because this GPS fix is too imprecise.': 'GPS स्थान पुरेसे अचूक नाही; पोहोचण्याचा अंदाज उपलब्ध नाही.',
    'Notification preferences': 'सूचना प्राधान्ये', 'Security alerts': 'सुरक्षा सूचना', 'My incident updates': 'माझ्या घटनेचे अपडेट',
    'Responder updates': 'मार्शलचे अपडेट', 'Connected server': 'जोडलेला सर्व्हर', 'Language': 'भाषा',
    'English': 'इंग्रजी', 'Hindi': 'हिंदी', 'Marathi': 'मराठी', 'Save': 'जतन करा', 'Cancel': 'रद्द करा',
    'Choose language': 'भाषा निवडा', 'Spoken announcement started': 'आवाजातील सूचना सुरू झाली', 'Speech is unavailable for this language on this device.': 'या डिव्हाइसवर या भाषेचा आवाज उपलब्ध नाही.',
    'Could not synchronize this language preference.': 'भाषा प्राधान्य जतन करता आले नाही.',
    'Speak emergency instruction': 'आपत्कालीन सूचना ऐका',
    'Retry': 'पुन्हा प्रयत्न करा', 'Close': 'बंद करा', 'Sign out': 'साइन आउट करा', 'Send': 'पाठवा',
    'Location permission was denied. Enter the incident address instead.': 'स्थानाची परवानगी नाकारली. त्याऐवजी घटनेचा पत्ता भरा.',
  },
};

export function translate(value: string, selected: Language = language): string {
  return selected === 'en' ? value : dictionaries[selected]?.[value] ?? value;
}
export function getLanguage(): Language { return language; }
export function subscribeLanguage(listener: () => void) { listeners.add(listener); return () => listeners.delete(listener); }
function notify() { listeners.forEach(listener => listener()); }
export async function setLanguage(value: Language) {
  language = value; hydrated = true; notify();
  try {
    if (Platform.OS === 'web') globalThis.localStorage?.setItem(KEY, value);
    else await SecureStore.setItemAsync(KEY, value);
  } catch { /* The in-memory selection remains usable for this session. */ }
}
export function LanguageBoot() {
  useEffect(() => {
    if (hydrated) return;
    hydrated = true;
    void (async () => {
      try {
        const stored = Platform.OS === 'web' ? globalThis.localStorage?.getItem(KEY) : await SecureStore.getItemAsync(KEY);
        if (stored === 'en' || stored === 'hi' || stored === 'mr') language = stored;
      } catch { language = 'en'; }
      notify();
    })();
  }, []);
  return null;
}
export function useLanguage(): [Language, (value: Language) => Promise<void>] {
  const value = useSyncExternalStore(subscribeLanguage, getLanguage, getLanguage);
  return [value, setLanguage];
}

function localize(node: ReactNode, selected: Language): ReactNode {
  if (typeof node === 'string') return translate(node, selected);
  if (Array.isArray(node)) return node.map((item, index) => createElement(Fragment, { key: index }, localize(item, selected)));
  return node;
}
export function LocalizedText(props: TextProps) {
  const selected = useSyncExternalStore(subscribeLanguage, getLanguage, getLanguage);
  const accessibilityLabel = typeof props.accessibilityLabel === 'string' ? translate(props.accessibilityLabel, selected) : props.accessibilityLabel;
  return createElement(Text, { ...props, accessibilityLabel }, localize(props.children, selected));
}
export function LocalizedTextInput(props: TextInputProps) {
  const selected = useSyncExternalStore(subscribeLanguage, getLanguage, getLanguage);
  return createElement(TextInput, { ...props,
    placeholder: props.placeholder ? translate(props.placeholder, selected) : props.placeholder,
    accessibilityLabel: props.accessibilityLabel ? translate(props.accessibilityLabel, selected) : props.accessibilityLabel,
  });
}

export const languageOptions: { value: Language; label: string }[] = [
  { value: 'en', label: 'English' }, { value: 'hi', label: 'हिन्दी' }, { value: 'mr', label: 'मराठी' },
];

export function LanguagePicker({ onChange }: { onChange?: (value: Language) => Promise<void> | void }) {
  const [selected, change] = useLanguage();
  const [error, setError] = useState('');
  return <View accessibilityLabel={translate('Choose language', selected)} style={{ gap: 8 }}>
    <Text style={{ fontWeight: '700' }}>{translate('Language', selected)}</Text>
    <View style={{ flexDirection: 'row', gap: 8 }}>
      {languageOptions.map(option => <Pressable key={option.value} accessibilityRole="radio"
        accessibilityState={{ selected: selected === option.value }} onPress={() => {
          setError('');
          void change(option.value).then(() => onChange?.(option.value)).catch(() => setError('Could not synchronize this language preference.'));
        }} style={{ flex: 1, padding: 12, borderRadius: 10, borderWidth: 1,
          borderColor: selected === option.value ? '#0f766e' : '#d1d5db', alignItems: 'center' }}>
        <Text style={{ fontWeight: selected === option.value ? '800' : '500' }}>
          {option.value === 'en' ? translate('English', selected) : option.label}
        </Text>
      </Pressable>)}
    </View>
    {!!error && <Text accessibilityRole="alert" style={{ color: '#B42318' }}>{translate(error, selected)}</Text>}
  </View>;
}

const announcements: Record<string, Record<Language, string>> = {
  emergency_activated: { en: 'Emergency activated.', hi: 'आपातकाल सक्रिय किया गया है।', mr: 'आपत्काल सुरू केले आहे.' },
  new_assignment: { en: 'New assignment. Proceed to incident location.', hi: 'नया आपातकालीन कार्य। घटना स्थल पर जाएँ।', mr: 'नवीन आपत्कालीन काम. घटनास्थळी जा.' },
  assignment_accepted: { en: 'Assignment accepted.', hi: 'कार्य स्वीकार किया गया।', mr: 'काम स्वीकारले.' },
  proceed: { en: 'Proceed to incident location.', hi: 'घटना स्थल पर जाएँ।', mr: 'घटनास्थळी जा.' },
  arrived: { en: 'Marshal arrived at the incident location.', hi: 'मार्शल घटना स्थल पर पहुँच गया है।', mr: 'मार्शल घटनास्थळी पोहोचले आहेत.' },
  investigation: { en: 'Investigation started.', hi: 'जाँच शुरू की गई।', mr: 'तपास सुरू झाला.' },
  evidence: { en: 'Evidence submitted.', hi: 'साक्ष्य जमा किए गए।', mr: 'पुरावा सादर केला.' },
  resolved: { en: 'Incident resolved.', hi: 'घटना का समाधान हो गया है।', mr: 'घटना सोडवली गेली आहे.' },
  cancelled: { en: 'Emergency cancelled.', hi: 'आपातकाल रद्द किया गया है।', mr: 'आपत्काल रद्द केला आहे.' },
};
export async function speakEmergency(id: keyof typeof announcements, selected: Language): Promise<'spoken' | 'unavailable'> {
  try {
    const Speech = await import('expo-speech');
    const voices = await Speech.getAvailableVoicesAsync();
    const selectedVoice = chooseVoice(voices, selected);
    if (!selectedVoice) return 'unavailable';
    Speech.speak(announcements[id]?.[selectedVoice.language] ?? announcements[id]?.en ?? 'Emergency activated.', { language: selectedVoice.voice.language,
      voice: selectedVoice.voice.identifier, rate: 0.92 });
    return 'spoken';
  } catch { return 'unavailable'; }
}

export function SpeakEmergencyButton({ announcement = 'new_assignment' }: { announcement?: keyof typeof announcements }) {
  const [selected] = useLanguage();
  const [status, setStatus] = useState<'idle' | 'spoken' | 'unavailable'>('idle');
  return <View style={{ gap: 6 }}>
    <Pressable accessibilityRole="button" onPress={() => {
      void speakEmergency(announcement, selected).then(setStatus);
    }} style={{ padding: 12, borderRadius: 10, backgroundColor: '#FFF', alignItems: 'center' }}>
      <Text>{translate('Speak emergency instruction', selected)}</Text>
    </Pressable>
    {status === 'spoken' && <Text accessibilityRole="status">{translate('Spoken announcement started', selected)}</Text>}
    {status === 'unavailable' && <Text accessibilityRole="alert">{translate('Speech is unavailable for this language on this device.', selected)}</Text>}
  </View>;
}

export function chooseVoice<T extends { language: string; identifier: string }>(voices: T[], selected: Language): { voice: T; language: Language } | null {
  const matching = voices.find(voice => voice.language.toLowerCase().split(/[-_]/)[0] === selected);
  if (matching) return { voice: matching, language: selected };
  const english = voices.find(voice => voice.language.toLowerCase().startsWith('en'));
  return english ? { voice: english, language: 'en' } : null;
}

