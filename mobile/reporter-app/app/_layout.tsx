import { Stack } from 'expo-router';
import { ActivityIndicator, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { AuthProvider, useAuth } from '../src/auth/AuthProvider';
import { LanguageBoot } from '../src/localization';
function Routes() {
  const { state } = useAuth();
  if (state.loading) return <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}><ActivityIndicator accessibilityLabel="Restoring session" /></View>;
  return <><LanguageBoot /><StatusBar style="dark" /><Stack screenOptions={{ headerTintColor: '#172C45', contentStyle: { backgroundColor: '#F3F6FA' } }}>
    <Stack.Protected guard={!state.profile}><Stack.Screen name="login" options={{ title: 'SecurePulse Reporter' }} /><Stack.Screen name="recover" options={{ title: 'Account recovery' }} /></Stack.Protected>
    <Stack.Protected guard={!!state.profile}><Stack.Screen name="(app)" options={{ headerShown: false }} /></Stack.Protected>
  </Stack></>;
}
export default function Layout() { return <AuthProvider><Routes /></AuthProvider>; }
