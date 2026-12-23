// Web: the profile modal, the rename modal and "Changer de compte".
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useQueryClient } from '@tanstack/react-query';
import Constants from 'expo-constants';
import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { Alert, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';

import { getBaseUrl } from '@/api/config';
import { Button } from '@/components/Button';
import { Pending } from '@/components/states';
import { Card, Hint, Row } from '@/components/ui';
import { dateTime } from '@/domain/format';
import { CACHE_KEY } from '@/queries/client';
import { useProfile } from '@/queries/hooks';
import { useSetTaxRegime } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { useProfileState } from '@/state/ProfileContext';
import { colors, fonts, spacing } from '@/theme/tokens';

export default function ProfileScreen() {
  const { profileId, clearProfile } = useProfileState();
  const profile = useProfile();
  const setRegime = useSetTaxRegime();
  const queryClient = useQueryClient();
  const online = useOnline();
  const [url, setUrl] = useState('');

  useFocusEffect(
    useCallback(() => {
      getBaseUrl().then(setUrl);
    }, []),
  );

  const switchProfile = () => {
    clearProfile();
    router.replace('/');
  };

  const clearCache = () =>
    Alert.alert('Clear cache', 'Remove the data saved on this phone and reload it?', [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Clear',
        style: 'destructive',
        onPress: async () => {
          await AsyncStorage.removeItem(CACHE_KEY);
          queryClient.resetQueries();
        },
      },
    ]);

  const data = profile.data;
  // While saving, the switch shows the requested value; on error it falls back.
  const taxesOn = setRegime.isPending ? setRegime.variables === 'BE' : data?.tax_regime === 'BE';

  return (
    <ScrollView contentContainerStyle={styles.container}>
      {!data ? (
        <Pending query={profile} />
      ) : (
        <>
          <Card>
            <Row label="Account ID" value={String(profileId)} />
            <Row label="Name" value={data.profileName} />
            <Button title="Rename" variant="ghost" onPress={() => router.push('/rename-profile')} />
          </Card>

          <Card>
            <View style={styles.switchRow}>
              <Text style={styles.switchLabel}>Belgian taxes (TOB, capital gains)</Text>
              <Switch
                accessibilityLabel="Belgian taxes"
                value={taxesOn}
                disabled={!online || setRegime.isPending}
                onValueChange={(on) => setRegime.mutate(on ? 'BE' : null)}
                trackColor={{ true: colors.blue }}
              />
            </View>
            {!online && <Hint color={colors.orange}>Offline: this can&apos;t be changed.</Hint>}
            {setRegime.error && <Hint color={colors.red}>{setRegime.error.message}</Hint>}
          </Card>
        </>
      )}

      <Button title="Switch profile" variant="ghost" onPress={switchProfile} />

      <Card>
        <Row label="Server" value={url} />
        <Button title="Server settings" variant="ghost" onPress={() => router.push('/server')} />
      </Card>

      <Card>
        <Row label="Version" value={Constants.expoConfig?.version ?? '—'} />
        <Row
          label="Last sync"
          value={profile.dataUpdatedAt ? dateTime(profile.dataUpdatedAt) : '—'}
        />
        <Button title="Clear cache" variant="ghost" onPress={clearCache} disabled={!online} />
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.md, gap: spacing.md },
  switchRow: { flexDirection: 'row', alignItems: 'center', gap: spacing.md },
  switchLabel: { flex: 1, color: colors.text, fontFamily: fonts.regular, fontSize: 14 },
});
