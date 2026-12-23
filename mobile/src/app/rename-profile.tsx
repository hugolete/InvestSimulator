import { router } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';

import { Button } from '@/components/Button';
import { useToast } from '@/components/Toast';
import { Field, Hint } from '@/components/ui';
import { useProfile } from '@/queries/hooks';
import { useRenameProfile } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, spacing } from '@/theme/tokens';

export default function RenameProfileModal() {
  const profile = useProfile();
  // null = untouched: the field then shows the current name.
  const [input, setInput] = useState<string | null>(null);
  const rename = useRenameProfile();
  const toast = useToast();
  const online = useOnline();
  const name = input ?? profile.data?.profileName ?? '';

  const submit = () =>
    rename.mutate(name.trim(), {
      onSuccess: () => {
        toast('Profile renamed.');
        router.back();
      },
    });

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Field
        label="New name"
        value={name}
        onChangeText={(value) => {
          setInput(value);
          rename.reset();
        }}
        maxLength={50}
        autoFocus
      />
      {!online && <Hint color={colors.orange}>Offline: the name can&apos;t be changed.</Hint>}
      {rename.error && <Hint color={colors.red}>{rename.error.message}</Hint>}
      <Button
        title="Save name"
        onPress={submit}
        loading={rename.isPending}
        disabled={!name.trim() || !online}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.lg, gap: spacing.md },
});
