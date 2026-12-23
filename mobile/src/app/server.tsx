import { useQueryClient } from '@tanstack/react-query';
import { router } from 'expo-router';
import { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, Text, TextInput } from 'react-native';

import { ApiError, request } from '@/api/client';
import { API_KEY, DEFAULT_BASE_URL, getBaseUrl, normalizeBaseUrl, setBaseUrl } from '@/api/config';
import type { Profile, ProfileSummary } from '@/api/types';
import { Button } from '@/components/Button';
import { useToast } from '@/components/Toast';
import { keys } from '@/queries/hooks';
import { useProfileState } from '@/state/ProfileContext';
import { colors, fonts, radius, spacing } from '@/theme/tokens';

type Status = { ok: boolean; message: string } | null;

function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403 || error.status === 422) {
      return 'Server reached, but the API key was refused. Check EXPO_PUBLIC_API_KEY in mobile/.env.';
    }
    return error.message;
  }
  return 'Unexpected answer: is this the InvestSimulator API?';
}

export default function ServerScreen() {
  const [url, setUrl] = useState('');
  const [status, setStatus] = useState<Status>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const queryClient = useQueryClient();
  const { profileId, clearProfile } = useProfileState();
  const toast = useToast();

  useEffect(() => {
    getBaseUrl().then(setUrl);
  }, []);

  const test = async () => {
    setTesting(true);
    setStatus(null);
    try {
      await request('/api', { baseUrl: normalizeBaseUrl(url) || DEFAULT_BASE_URL });
      setStatus({ ok: true, message: 'Connected' });
    } catch (error) {
      setStatus({ ok: false, message: describeError(error) });
    } finally {
      setTesting(false);
    }
  };

  /** Often only the PC's IP changed: the profile is kept if this server has it, with its name. */
  const hasSelectedProfile = async (baseUrl: string) => {
    const name = queryClient.getQueryData<Profile>(keys.profile(profileId))?.profileName;
    try {
      const profiles = await request<ProfileSummary[]>('/api/profiles', { baseUrl });
      return profiles.some((p) => p.id === profileId && p.name === name);
    } catch {
      return false;
    }
  };

  const save = async () => {
    setSaving(true);
    const next = normalizeBaseUrl(url) || DEFAULT_BASE_URL;
    const changed = next !== (await getBaseUrl());
    // On another server the same ID can be someone else: checked before the address is used.
    const keep = !changed || profileId === null || (await hasSelectedProfile(next));
    if (!keep) clearProfile();
    setUrl(await setBaseUrl(url));
    // Another server has other data: drop what was loaded and reload.
    queryClient.resetQueries();
    setSaving(false);

    if (keep) {
      setStatus({ ok: true, message: 'Saved' });
      return;
    }
    toast('Address saved. Choose your profile again.');
    // The tabs underneath lead to the picker, now that no profile is selected.
    if (router.canGoBack()) router.back();
    else router.replace('/');
  };

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Text style={styles.label}>API address</Text>
      <TextInput
        accessibilityLabel="API address"
        style={styles.input}
        value={url}
        onChangeText={(value) => {
          setUrl(value);
          setStatus(null);
        }}
        placeholder={DEFAULT_BASE_URL}
        placeholderTextColor={colors.textDim}
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType="url"
      />
      <Text style={styles.hint}>
        The IP of the PC running the backend, on the same Wi-Fi. Leave empty to use the default.
      </Text>
      {API_KEY === '' && (
        <Text style={styles.warning}>No API key: set EXPO_PUBLIC_API_KEY in mobile/.env.</Text>
      )}
      <Button title="Test connection" onPress={test} loading={testing} />
      <Button title="Save" onPress={save} variant="ghost" loading={saving} />
      {status && (
        <Text
          accessibilityRole="alert"
          style={[styles.status, { color: status.ok ? colors.green : colors.red }]}>
          {status.message}
        </Text>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.lg, gap: spacing.md },
  label: { color: colors.textMuted, fontFamily: fonts.semiBold, fontSize: 13 },
  input: {
    minHeight: 48,
    paddingHorizontal: spacing.md,
    color: colors.text,
    fontFamily: fonts.mono,
    backgroundColor: colors.bgPressed,
    borderColor: colors.inputBorder,
    borderWidth: 1,
    borderRadius: radius.sm,
  },
  hint: { color: colors.textDim, fontFamily: fonts.regular, fontSize: 13 },
  warning: { color: colors.orange, fontFamily: fonts.regular, fontSize: 13 },
  status: { fontFamily: fonts.semiBold, fontSize: 14, textAlign: 'center' },
});
