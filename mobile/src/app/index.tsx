import { router } from 'expo-router';
import { StyleSheet, Text, View } from 'react-native';

import { Button } from '@/components/Button';
import { colors, fonts, spacing } from '@/theme/tokens';

// Placeholder: the profile picker replaces this screen in phase 1.
export default function HomeScreen() {
  return (
    <View style={styles.container}>
      <Text style={styles.title}>
        Invest<Text style={styles.accent}>Simulator</Text>
      </Text>
      <Text style={styles.subtitle}>Stock, ETF and crypto trading simulator.</Text>
      <Button title="Server settings" onPress={() => router.push('/server')} />
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, justifyContent: 'center', padding: spacing.lg, gap: spacing.md },
  title: { color: colors.text, fontFamily: fonts.bold, fontSize: 28, textAlign: 'center' },
  accent: { color: colors.blue },
  subtitle: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 14,
    textAlign: 'center',
  },
});
