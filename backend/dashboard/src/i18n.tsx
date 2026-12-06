import { useState, useSyncExternalStore } from 'react';

export type Language = 'en' | 'hi' | 'mr';
const key = 'securepulse.language.v1';
let language: Language = (() => {
  try { const saved = localStorage.getItem(key); return saved === 'hi' || saved === 'mr' ? saved : 'en'; }
  catch { return 'en'; }
})();
const listeners = new Set<() => void>();
const translations: Partial<Record<Language, Record<string, string>>> = {
  hi: {
    'Language': 'भाषा', 'English': 'अंग्रेज़ी', 'Hindi': 'हिन्दी', 'Marathi': 'मराठी',
    'Account menu': 'खाता मेनू',
    'Live updates connected': 'लाइव अपडेट जुड़े हुए हैं', 'Live updates disconnected': 'लाइव अपडेट डिस्कनेक्ट हैं',
    'Property': 'संपत्ति', 'Add property': 'संपत्ति जोड़ें', 'Edit shop location': 'दुकान की लोकेशन बदलें',
    'Sign out': 'साइन आउट करें', 'Signing out…': 'साइन आउट हो रहा है…', 'Incident history': 'घटना का इतिहास',
    'Marshal fleet': 'मार्शल दल', 'Incident details': 'घटना का विवरण', 'Reported': 'रिपोर्ट किया गया',
    'Location': 'लोकेशन', 'Reporter': 'रिपोर्टर', 'Details': 'विवरण', 'Evidence': 'साक्ष्य',
    'Assignment history': 'असाइनमेंट का इतिहास', 'Responder location': 'मार्शल की लोकेशन',
    'Estimated arrival:': 'पहुँचने का अनुमानित समय:', 'Location updated recently': 'लोकेशन हाल ही में अपडेट हुई',
    'Waiting for the responder to share a location.': 'मार्शल की लोकेशन की प्रतीक्षा है।',
    'Emergency SOS': 'आपातकालीन SOS', 'Emergency activated': 'आपातकाल सक्रिय किया गया है',
    'Emergency cancelled': 'आपातकाल रद्द किया गया है', 'New assignment': 'नया आपातकालीन कार्य',
    'Assignment accepted': 'कार्य स्वीकार किया गया', 'Proceed to incident location': 'घटना स्थल पर जाएँ',
    'Marshal arrived': 'मार्शल पहुँच गया है', 'Investigation started': 'जाँच शुरू की गई',
    'Evidence submitted': 'साक्ष्य जमा किए गए', 'Incident resolved': 'घटना का समाधान हो गया है',
    'Emergency cancelled.': 'आपातकाल रद्द किया गया है।', 'Supervisor review': 'पर्यवेक्षक की समीक्षा',
    'Approve and close incident': 'स्वीकृत करें और घटना बंद करें', 'Return to investigation': 'जाँच के लिए वापस भेजें',
    'Select an incident to review its details, evidence, and response.': 'विवरण, साक्ष्य और प्रतिक्रिया देखने के लिए घटना चुनें।',
    'Dashboard views': 'डैशबोर्ड दृश्य', 'Live monitoring': 'लाइव निगरानी', 'Incidents': 'घटनाएँ',
    'Hide camera wizard': 'कैमरा सेटअप छिपाएँ', 'Add camera': 'कैमरा जोड़ें',
    'Live connection interrupted. Reconnecting; data refreshes automatically.': 'लाइव कनेक्शन टूटा है। फिर से जुड़ रहे हैं; डेटा अपने आप रीफ़्रेश होगा।',
    'Loading dashboard data...': 'डैशबोर्ड डेटा लोड हो रहा है…', 'No cameras are configured.': 'कोई कैमरा सेट नहीं है।',
    'Requests urgent marshal dispatch to': 'मार्शल को तुरंत भेजने का अनुरोध:',
    'Use Edit shop location to save coordinates and enable SOS.': 'दुकान की लोकेशन सहेजें और SOS चालू करें।',
    'SOS received': 'SOS प्राप्त हुआ', 'Dispatch status': 'डिस्पैच स्थिति',
    'Escalated to dispatchers; no marshal is assigned yet.': 'डिस्पैचर को भेजा गया है; अभी कोई मार्शल नियुक्त नहीं है।',
    'Attach SOS evidence (JPG, PNG or MP4)': 'SOS साक्ष्य जोड़ें (JPG, PNG या MP4)',
    'Physical panic buttons': 'भौतिक पैनिक बटन', 'Button name': 'बटन का नाम', 'Register panic button': 'पैनिक बटन पंजीकृत करें',
    'Copy this credential to the physical button over a trusted connection. It is shown once.': 'इस क्रेडेंशियल को सुरक्षित कनेक्शन से भौतिक बटन में कॉपी करें। यह केवल एक बार दिखेगा।',
    'Hide credential': 'क्रेडेंशियल छिपाएँ', 'SOS — dispatch to shop': 'SOS — दुकान पर सहायता भेजें',
    'OFFERED': 'प्रस्तावित', 'ACCEPTED': 'स्वीकार किया गया', 'EN_ROUTE': 'रास्ते में', 'ON_SCENE': 'पहुँच गया',
    'INVESTIGATING': 'जाँच जारी', 'PENDING_REVIEW': 'समीक्षा लंबित', 'COMPLETED': 'पूरा हुआ',
    'Could not synchronize language preference.': 'भाषा प्राथमिकता सहेजी नहीं जा सकी।',
    'Welcome back': 'वापसी पर स्वागत है', 'Create your account': 'अपना खाता बनाएँ', 'Tell us about your property': 'अपनी संपत्ति के बारे में बताएँ',
    'Sign in to monitor your properties and manage incidents.': 'अपनी संपत्तियों की निगरानी और घटनाओं का प्रबंधन करने के लिए साइन इन करें।',
    'Select property': 'संपत्ति चुनें', 'Address not provided': 'पता उपलब्ध नहीं', 'owner': 'मालिक', 'dispatcher': 'डिस्पैचर', 'reporter': 'रिपोर्टर',
    'Email': 'ईमेल', 'Password': 'पासवर्ड', 'Full name': 'पूरा नाम', 'Property name': 'संपत्ति का नाम', 'Property address': 'संपत्ति का पता',
    'Complete property details': 'संपत्ति का विवरण पूरा करें', 'Add your property': 'अपनी संपत्ति जोड़ें',
    'Each property has its own cameras, incidents, and access permissions.': 'हर संपत्ति के अपने कैमरे, घटनाएँ और पहुँच अनुमतियाँ होती हैं।',
    'Save the shop coordinates to enable one-tap SOS at this location.': 'एक-टैप SOS चालू करने के लिए दुकान के निर्देशांक सहेजें।',
    'Sign in': 'साइन इन करें', 'Create an account': 'खाता बनाएँ', 'Please wait…': 'कृपया प्रतीक्षा करें…',
    'Camera incident': 'कैमरा घटना', 'Reported incident': 'रिपोर्ट की गई घटना',
    'Location is stale or its update time is unavailable. Showing the last reported position.': 'लोकेशन पुरानी है या अपडेट समय उपलब्ध नहीं। अंतिम बताई गई लोकेशन दिख रही है।',
    'Under 1 min': '1 मिनट से कम', 'Open': 'खुला', 'DISPATCHING': 'डिस्पैच जारी', 'ESCALATED': 'एस्केलेट किया गया',
  },
  mr: {
    'Language': 'भाषा', 'English': 'इंग्रजी', 'Hindi': 'हिंदी', 'Marathi': 'मराठी',
    'Account menu': 'खाते मेनू',
    'Live updates connected': 'लाइव्ह अपडेट जोडलेले आहेत', 'Live updates disconnected': 'लाइव्ह अपडेट खंडित आहेत',
    'Property': 'मालमत्ता', 'Add property': 'मालमत्ता जोडा', 'Edit shop location': 'दुकानाचे स्थान बदला',
    'Sign out': 'साइन आउट करा', 'Signing out…': 'साइन आउट होत आहे…', 'Incident history': 'घटनेचा इतिहास',
    'Marshal fleet': 'मार्शल पथक', 'Incident details': 'घटनेचा तपशील', 'Reported': 'नोंदवले',
    'Location': 'स्थान', 'Reporter': 'नोंद करणारी व्यक्ती', 'Details': 'तपशील', 'Evidence': 'पुरावा',
    'Assignment history': 'कामाचा इतिहास', 'Responder location': 'मार्शलचे स्थान',
    'Estimated arrival:': 'पोहोचण्याचा अंदाजित वेळ:', 'Location updated recently': 'स्थान नुकतेच अद्ययावत झाले',
    'Waiting for the responder to share a location.': 'मार्शलच्या स्थानाची प्रतीक्षा आहे.',
    'Emergency SOS': 'आपत्कालीन SOS', 'Emergency activated': 'आपत्काल सुरू केले आहे',
    'Emergency cancelled': 'आपत्काल रद्द केला आहे', 'New assignment': 'नवीन आपत्कालीन काम',
    'Assignment accepted': 'काम स्वीकारले', 'Proceed to incident location': 'घटनास्थळी जा',
    'Marshal arrived': 'मार्शल पोहोचले आहेत', 'Investigation started': 'तपास सुरू झाला',
    'Evidence submitted': 'पुरावा सादर केला', 'Incident resolved': 'घटना सोडवली गेली आहे',
    'Emergency cancelled.': 'आपत्काल रद्द केला आहे.', 'Supervisor review': 'पर्यवेक्षकाचे पुनरावलोकन',
    'Approve and close incident': 'मान्य करून घटना बंद करा', 'Return to investigation': 'तपासासाठी परत पाठवा',
    'Select an incident to review its details, evidence, and response.': 'तपशील, पुरावा आणि प्रतिसाद पाहण्यासाठी घटना निवडा.',
    'Dashboard views': 'डॅशबोर्ड दृश्ये', 'Live monitoring': 'थेट निरीक्षण', 'Incidents': 'घटना',
    'Hide camera wizard': 'कॅमेरा सेटअप लपवा', 'Add camera': 'कॅमेरा जोडा',
    'Live connection interrupted. Reconnecting; data refreshes automatically.': 'थेट कनेक्शन तुटले आहे. पुन्हा जोडत आहोत; माहिती आपोआप अद्ययावत होईल.',
    'Loading dashboard data...': 'डॅशबोर्डची माहिती लोड होत आहे…', 'No cameras are configured.': 'कोणताही कॅमेरा सेट केलेला नाही.',
    'Requests urgent marshal dispatch to': 'मार्शलला तातडीने पाठवण्याची विनंती:',
    'Use Edit shop location to save coordinates and enable SOS.': 'दुकानाचे स्थान जतन करा आणि SOS सुरू करा.',
    'SOS received': 'SOS मिळाला', 'Dispatch status': 'डिस्पॅच स्थिती',
    'Escalated to dispatchers; no marshal is assigned yet.': 'डिस्पॅचरकडे पाठवले आहे; अजून मार्शल नेमलेला नाही.',
    'Attach SOS evidence (JPG, PNG or MP4)': 'SOS पुरावा जोडा (JPG, PNG किंवा MP4)',
    'Physical panic buttons': 'भौतिक पॅनिक बटणे', 'Button name': 'बटणाचे नाव', 'Register panic button': 'पॅनिक बटण नोंदवा',
    'Copy this credential to the physical button over a trusted connection. It is shown once.': 'ही ओळख सुरक्षित जोडणीवरून भौतिक बटणात नक्कल करा. ती एकदाच दिसेल.',
    'Hide credential': 'ओळख लपवा', 'SOS — dispatch to shop': 'SOS — दुकानाकडे मदत पाठवा',
    'OFFERED': 'प्रस्तावित', 'ACCEPTED': 'स्वीकारले', 'EN_ROUTE': 'मार्गावर', 'ON_SCENE': 'पोहोचले',
    'INVESTIGATING': 'तपास सुरू', 'PENDING_REVIEW': 'पुनरावलोकन प्रलंबित', 'COMPLETED': 'पूर्ण',
    'Could not synchronize language preference.': 'भाषा प्राधान्य जतन करता आले नाही.',
    'Welcome back': 'पुन्हा स्वागत आहे', 'Create your account': 'तुमचे खाते तयार करा', 'Tell us about your property': 'तुमच्या मालमत्तेबद्दल सांगा',
    'Sign in to monitor your properties and manage incidents.': 'तुमच्या मालमत्तेचे निरीक्षण आणि घटनांचे व्यवस्थापन करण्यासाठी साइन इन करा.',
    'Select property': 'मालमत्ता निवडा', 'Address not provided': 'पत्ता दिलेला नाही', 'owner': 'मालक', 'dispatcher': 'डिस्पॅचर', 'reporter': 'नोंद करणारी व्यक्ती',
    'Email': 'ईमेल', 'Password': 'पासवर्ड', 'Full name': 'पूर्ण नाव', 'Property name': 'मालमत्तेचे नाव', 'Property address': 'मालमत्तेचा पत्ता',
    'Complete property details': 'मालमत्तेचा तपशील पूर्ण करा', 'Add your property': 'तुमची मालमत्ता जोडा',
    'Each property has its own cameras, incidents, and access permissions.': 'प्रत्येक मालमत्तेचे स्वतःचे कॅमेरे, घटना आणि प्रवेश परवानग्या असतात.',
    'Save the shop coordinates to enable one-tap SOS at this location.': 'एका टॅपने SOS सुरू करण्यासाठी दुकानाचे निर्देशांक जतन करा.',
    'Sign in': 'साइन इन करा', 'Create an account': 'खाते तयार करा', 'Please wait…': 'कृपया थांबा…',
    'Camera incident': 'कॅमेरा घटना', 'Reported incident': 'नोंदवलेली घटना',
    'Location is stale or its update time is unavailable. Showing the last reported position.': 'स्थान जुने आहे किंवा अपडेटची वेळ उपलब्ध नाही. शेवटचे कळवलेले स्थान दाखवत आहोत.',
    'Under 1 min': '१ मिनिटापेक्षा कमी', 'Open': 'उघडे', 'DISPATCHING': 'डिस्पॅच सुरू', 'ESCALATED': 'वाढीव मदत मागितली',
  },
};
export function t(source: string, lang = language): string { return translations[lang]?.[source] ?? source; }
export function getLanguage(): Language { return language; }
export function setLanguage(value: Language) {
  language = value;
  try { localStorage.setItem(key, value); } catch { /* Keep the current tab usable if storage is blocked. */ }
  listeners.forEach(listener => listener());
}
export function hasStoredLanguage(): boolean {
  try { return localStorage.getItem(key) !== null; } catch { return false; }
}
export function subscribeLanguage(listener: () => void) { listeners.add(listener); return () => listeners.delete(listener); }
export function useLanguage(): [Language, typeof setLanguage] {
  const value = useSyncExternalStore(subscribeLanguage, getLanguage, getLanguage);
  return [value, setLanguage];
}
export function LanguagePicker({ onChange }: { onChange?: (language: Language) => Promise<void> | void }) {
  const [selected, changeLanguage] = useLanguage();
  const [error, setError] = useState(false);
  async function selectLanguage(value: Language) {
    changeLanguage(value);
    setError(false);
    try { await onChange?.(value); }
    catch { setError(true); }
  }
  return <div className="language-picker">
    <label>
      <span className="language-label">{t('Language', selected)}</span>
      <select value={selected} onChange={event => void selectLanguage(event.target.value as Language)}>
        <option value="en" lang="en">English</option>
        <option value="hi" lang="hi">हिन्दी</option>
        <option value="mr" lang="mr">मराठी</option>
      </select>
    </label>
    {error && <span role="alert">{t('Could not synchronize language preference.', selected)}</span>}
  </div>;
}

