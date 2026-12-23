// Web "/create-profile".
import { router } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet, Switch, Text, View } from 'react-native';

import { Button } from '@/components/Button';
import { useToast } from '@/components/Toast';
import { Field, Hint } from '@/components/ui';
import { useCreateProfile } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, fonts, spacing } from '@/theme/tokens';

export default function CreateProfileScreen() {
  const [name, setName] = useState('');
  const [taxes, setTaxes] = useState(true);
  const create = useCreateProfile();
  const toast = useToast();
  const online = useOnline();

  const submit = () =>
    create.mutate(
      { name: name.trim(), taxes },
      {
        onSuccess: ({ id, taxError }) => {
          if (taxError) {
            toast(`Profile created, but taxes could not be turned off: ${taxError}`, 'error');
          } else {
            toast('Profile created.');
          }
          router.dismissTo({ pathname: '/', params: { created: String(id) } });
        },
      },
    );

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Field
        label="Profile name"
        value={name}
        onChangeText={(value) => {
          setName(value);
          create.reset();
        }}
        maxLength={50}
        autoFocus
      />
      <View style={styles.switchRow}>
        <Text style={styles.switchLabel}>Apply Belgian taxes (TOB, capital gains)</Text>
        <Switch
          accessibilityLabel="Apply Belgian taxes"
          value={taxes}
          onValueChange={setTaxes}
          trackColor={{ true: colors.blue }}
        />
      </View>
      <Hint>A new profile starts with $2,000.</Hint>
      {!online && <Hint color={colors.orange}>Offline: a profile can&apos;t be created.</Hint>}
      {create.error && <Hint color={colors.red}>{create.error.message}</Hint>}
      <Button
        title="Create profile"
        onPress={submit}
        loading={create.isPending}
        disabled={!name.trim() || !online}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.lg, gap: spacing.md },
  switchRow: { flexDirection: 'row', alignItems: 'center', gap: spacing.md },
  switchLabel: { flex: 1, color: colors.text, fontFamily: fonts.regular, fontSize: 14 },
});
