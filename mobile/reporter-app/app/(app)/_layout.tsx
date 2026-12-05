import { Stack } from 'expo-router';
import { NotificationBridge } from '../../src/components/NotificationBridge';
import { View } from 'react-native';
import { BottomNavigation } from '../../src/components/BottomNavigation';
export default function AppLayout() {
  return <View style={{ flex: 1 }}><NotificationBridge /><Stack screenOptions={{ headerTintColor: '#172C45', headerShadowVisible: false, headerTitleStyle: { fontWeight: '700' }, contentStyle: { backgroundColor: '#F3F6FA' } }}>
    <Stack.Screen name="index" options={{ title: 'SecurePulse' }} />
    <Stack.Screen name="alerts/index" options={{ title: 'Alerts' }} />
    <Stack.Screen name="alerts/[id]" options={{ title: 'Alert details' }} />
    <Stack.Screen name="cameras/index" options={{ title: 'Cameras' }} />
    <Stack.Screen name="cameras/[id]" options={{ title: 'Camera details' }} />
    <Stack.Screen name="profile" options={{ title: 'Profile' }} />
    <Stack.Screen name="settings" options={{ title: 'Settings' }} />
    <Stack.Screen name="report" options={{ title: 'Report incident' }} />
    <Stack.Screen name="incidents/index" options={{ title: 'My reports' }} />
    <Stack.Screen name="incidents/[id]" options={{ title: 'Incident report' }} />
  </Stack><BottomNavigation /></View>;
}
