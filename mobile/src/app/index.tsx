// Profile picker (web "/").
import { Redirect, router, useLocalSearchParams } from 'expo-router';
import { useEffect, useState } from 'react';
import { FlatList, Pressable, RefreshControl, StyleSheet, Text, View } from 'react-native';

import { getBaseUrl } from '@/api/config';
import { Button } from '@/components/Button';
import { EmptyState, ErrorState, Pending } from '@/components/states';
import { useProfiles, useRefresh } from '@/queries/hooks';
import { useProfileState } from '@/state/ProfileContext';
import { colors, fonts, radius, spacing } from '@/theme/tokens';

export default function ProfilePicker() {
  const { profileId, selectProfile } = useProfileState();
  const { created } = useLocalSearchParams<{ created?: string }>();
  const profiles = useProfiles();
  const { refreshing, refresh } = useRefresh();
  const [url, setUrl] = useState('');

  useEffect(() => {
    getBaseUrl().then(setUrl);
  }, [profiles.errorUpdatedAt]);

  // Restores the last profile, like the web does from localStorage.
  if (profileId !== null) return <Redirect href="/dashboard" />;

  return (
    <View style={styles.container}>
      <Text style={styles.title}>
        Invest<Text style={styles.accent}>Simulator</Text>
      </Text>
      <Text style={styles.subtitle}>Choose a profile</Text>

      {!profiles.data && profiles.error ? (
        <ErrorState
          message={`${profiles.error.message}\n${url}`}
          onRetry={() => profiles.refetch()}
        />
      ) : !profiles.data ? (
        <Pending query={profiles} />
      ) : (
        <FlatList
          data={profiles.data}
          keyExtractor={(item) => String(item.id)}
          contentContainerStyle={styles.list}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}
          ListEmptyComponent={<EmptyState message="No profile yet." />}
          renderItem={({ item }) => (
            <Pressable
              accessibilityRole="button"
              onPress={() => selectProfile(item.id)}
              style={({ pressed }) => [
                styles.card,
                String(item.id) === created && styles.created,
                pressed && styles.pressed,
              ]}>
              <Text style={styles.name}>👤 {item.name}</Text>
              <Text style={styles.id}>ID {item.id}</Text>
            </Pressable>
          )}
        />
      )}

      <View style={styles.footer}>
        <Button title="Create a new profile" onPress={() => router.push('/create-profile')} />
        <Button title="Server settings" variant="ghost" onPress={() => router.push('/server')} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, padding: spacing.lg, gap: spacing.md },
  title: { color: colors.text, fontFamily: fonts.bold, fontSize: 28, textAlign: 'center' },
  accent: { color: colors.blue },
  subtitle: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 14,
    textAlign: 'center',
  },
  list: { gap: spacing.sm },
  card: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    minHeight: 56,
    paddingHorizontal: spacing.md,
    backgroundColor: colors.bgCard,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.md,
  },
  created: { borderColor: colors.blue },
  pressed: { backgroundColor: colors.bgPressed },
  name: { color: colors.text, fontFamily: fonts.semiBold, fontSize: 16, flexShrink: 1 },
  id: { color: colors.textDim, fontFamily: fonts.mono, fontSize: 12 },
  footer: { gap: spacing.sm, marginTop: 'auto' },
});
