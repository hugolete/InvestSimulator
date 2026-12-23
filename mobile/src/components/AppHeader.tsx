// Header of the tabs: profile name, total value and cash, like the web header.
import { StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { usd } from '@/domain/format';
import { cashOf } from '@/domain/portfolio';
import { useProfile } from '@/queries/hooks';
import { colors, fonts, radius, spacing } from '@/theme/tokens';

import { OfflineBanner } from './states';

export function AppHeader() {
  const insets = useSafeAreaInsets();
  const profile = useProfile();
  const data = profile.data;

  return (
    <View style={[styles.header, { paddingTop: insets.top }]}>
      <View style={styles.row}>
        <View style={styles.identity}>
          <Text style={styles.name} numberOfLines={1}>
            {data?.profileName ?? 'InvestSimulator'}
          </Text>
          {data?.tax_regime === 'BE' && <Text style={styles.badge}>Belgian taxes</Text>}
        </View>
        {data && (
          <View style={styles.amounts}>
            <Text style={styles.total}>{usd(data.total_worth)}</Text>
            <Text style={styles.cash}>Cash {usd(cashOf(data))}</Text>
          </View>
        )}
      </View>
      <OfflineBanner query={profile} />
    </View>
  );
}

const styles = StyleSheet.create({
  header: {
    backgroundColor: colors.bgCard,
    borderBottomColor: colors.border,
    borderBottomWidth: 1,
  },
  row: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: spacing.md,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
    minHeight: 56,
  },
  identity: { flex: 1, alignItems: 'flex-start', gap: spacing.xs },
  name: { color: colors.text, fontFamily: fonts.bold, fontSize: 17 },
  badge: {
    color: colors.cyan,
    fontFamily: fonts.semiBold,
    fontSize: 10,
    borderColor: colors.inputBorder,
    borderWidth: 1,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.sm,
    paddingVertical: 2,
  },
  amounts: { alignItems: 'flex-end' },
  total: { color: colors.text, fontFamily: fonts.monoBold, fontSize: 16 },
  cash: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 12 },
});
