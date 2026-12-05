import { Pressable, StyleSheet } from 'react-native';
import { theme } from '../theme';
import { LocalizedText as Text } from '../localization';

interface PrimaryButtonProps {
  label: string;
  onPress: () => void;
  disabled?: boolean;
  variant?: 'primary' | 'secondary' | 'danger';
}

export function PrimaryButton({ label, onPress, disabled = false, variant = 'primary' }: PrimaryButtonProps) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        variant === 'secondary' && styles.secondary,
        variant === 'danger' && styles.danger,
        pressed && styles.pressed,
        disabled && styles.disabled,
      ]}
    >
      <Text style={[styles.label, variant === 'secondary' && styles.secondaryLabel]}>{label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: { alignItems: 'center', justifyContent: 'center', backgroundColor: theme.primary, borderRadius: 12, padding: 16, minHeight: 54 },
  pressed: { opacity: 0.8 },
  disabled: { opacity: 0.5 },
  label: { color: '#ffffff', fontSize: 16, fontWeight: '700' },
  secondary: { backgroundColor: theme.primarySoft, borderColor: '#ABD0C9', borderWidth: 1 },
  danger: { backgroundColor: theme.danger, minHeight: 58, justifyContent: 'center', borderWidth: 2, borderColor: '#7f1d1d' },
  secondaryLabel: { color: '#076B65' },
});
