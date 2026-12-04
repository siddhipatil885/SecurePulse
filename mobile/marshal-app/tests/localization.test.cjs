const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

function load() {
  const saved = new Map();
  const mocks = {
    react: { useSyncExternalStore: (_subscribe, get) => get(), useEffect: () => {}, useState: value => [value, () => {}], Fragment: 'fragment' },
    'react/jsx-runtime': { jsx: () => null, jsxs: () => null, Fragment: 'fragment' },
    'react-native': { Platform: { OS: 'android' }, Pressable: 'pressable', Text: 'text', TextInput: 'input', View: 'view' },
    'expo-secure-store': { setItemAsync: async (key, value) => saved.set(key, value), getItemAsync: async key => saved.get(key) },
  };
  const source = ts.transpileModule(fs.readFileSync(require.resolve('../localization.tsx'), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(source, { exports, require: id => mocks[id], createElement: () => null, globalThis, Promise, Set, console });
  return { api: exports, saved };
}

test('language switching translates emergency copy, persists, and falls back to English', async () => {
  const { api, saved } = load();
  await api.setLanguage('hi');
  assert.equal(api.translate('Emergency activated'), 'आपातकाल सक्रिय किया गया है');
  assert.equal(saved.get('securepulse.language.v1'), 'hi');
  assert.equal(api.translate('Untranslated phrase'), 'Untranslated phrase');
});

test('voice choice prefers matching language, falls back to English, and tolerates no voice', () => {
  const { api } = load();
  const voices = [{ identifier: 'hi-IN', language: 'hi-IN' }, { identifier: 'en-US', language: 'en-US' }];
  assert.equal(api.chooseVoice(voices, 'hi').voice.identifier, 'hi-IN');
  assert.equal(api.chooseVoice([voices[1]], 'mr').language, 'en');
  assert.equal(api.chooseVoice([], 'mr'), null);
});
