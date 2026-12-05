import { StyleSheet, View } from 'react-native';
import { theme } from '../theme';
import { LocalizedText as Text } from '../localization';

interface InfoCardProps {
  label: string;
  value: string;
  detail?: string;
}

export function InfoCard({ label, value, detail }: InfoCardProps) {
  return (
    <View style={styles.card}>
      <Text style={styles.label}>{label}</Text>
      <Text style={styles.value}>{value}</Text>
      {detail ? <Text style={styles.detail}>{detail}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  card: { flexGrow: 1, flexBasis: '44%', minWidth: 140, backgroundColor: theme.surface, borderColor: theme.border, borderRadius: 16, borderWidth: 1, padding: 20 },
  label: { color: theme.muted, fontSize: 13, fontWeight: '600', letterSpacing: 0.5 },
  value: { color: theme.text, fontSize: 32, fontWeight: '800', marginTop: 6 },
  detail: { color: theme.muted, fontSize: 13, marginTop: 4 },
});
