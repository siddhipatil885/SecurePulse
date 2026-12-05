import { router, usePathname } from 'expo-router';
import { Pressable, StyleSheet, View } from 'react-native';
import { LocalizedText as Text, translate, useLanguage } from '../localization';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { theme } from '../theme';

const destinations = [
  { label: 'Overview', path: '/' }, { label: 'Alerts', path: '/alerts' },
  { label: 'Cameras', path: '/cameras' }, { label: 'Account', path: '/profile' },
] as const;

export function BottomNavigation() {
  const pathname = usePathname();
  const [language] = useLanguage();
  const insets = useSafeAreaInsets();
  return <View style={[styles.bar, { paddingBottom: Math.max(insets.bottom, 8) }]}>
    {destinations.map(item => {
      const selected = item.path === '/' ? pathname === '/' : pathname.startsWith(item.path);
      return <Pressable key={item.path} accessibilityRole="button" accessibilityState={{ selected }}
        accessibilityLabel={translate(item.label, language)} onPress={() => router.navigate(item.path)}
        style={({ pressed }) => [styles.item, selected && styles.active, pressed && { opacity: 0.65 }]}>
        <View style={[styles.indicator, selected && { backgroundColor: theme.primary }]} />
        <Text style={[styles.label, selected && { color: theme.primary }]}>{item.label}</Text>
      </Pressable>;
    })}
  </View>;
}
const styles = StyleSheet.create({
  bar: { flexDirection: 'row', backgroundColor: theme.surface, borderTopWidth: 1, borderColor: theme.border, paddingTop: 8, paddingHorizontal: 8, gap: 4 },
  item: { flex: 1, alignItems: 'center', justifyContent: 'center', minHeight: 52, padding: 6, gap: 6, borderRadius: 12 },
  active: { backgroundColor: theme.primarySoft },
  indicator: { height: 3, width: 20, borderRadius: 2, backgroundColor: 'transparent' },
  label: { fontSize: 12, fontWeight: '700', color: theme.muted, textAlign: 'center' },
});
