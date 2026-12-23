// Summary, breakdowns and the current year (sections 1-3 of the web TaxesPage).
import { router } from 'expo-router';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import type { TaxSummary } from '@/api/types';
import { Button } from '@/components/Button';
import { EmptyState } from '@/components/states';
import { Card, Hint, Row, SectionTitle, StatTile } from '@/components/ui';
import { eur, usd } from '@/domain/format';
import { useRefresh } from '@/queries/hooks';
import { useOnline } from '@/queries/useOnline';
import { colors, fonts, spacing } from '@/theme/tokens';

/** A bar proportional to value / max, without a chart library. */
function Bar({ value, max, color }: { value: number; max: number; color: string }) {
  const ratio = max > 0 ? Math.min(1, Math.abs(value) / max) : 0;
  return (
    <View style={styles.track}>
      <View style={[styles.fill, { width: `${ratio * 100}%`, backgroundColor: color }]} />
    </View>
  );
}

function Breakdown({
  title,
  rows,
  color,
  empty,
}: {
  title: string;
  rows: { key: string; value: number; detail?: string }[];
  color: string;
  empty: string;
}) {
  const max = Math.max(0, ...rows.map((r) => Math.abs(r.value)));
  return (
    <>
      <SectionTitle>{title}</SectionTitle>
      <Card>
        {rows.length === 0 && <EmptyState message={empty} />}
        {rows.map((row) => (
          <View key={row.key} style={styles.item}>
            <Row label={row.key} value={eur(row.value)} />
            <Bar value={row.value} max={max} color={color} />
            {row.detail && <Text style={styles.detail}>{row.detail}</Text>}
          </View>
        ))}
      </Card>
    </>
  );
}

export function Overview({ taxes }: { taxes: TaxSummary }) {
  const { refreshing, refresh } = useRefresh();
  const online = useOnline();

  const outstanding = taxes.outstanding_eur ?? 0;
  const isCredit = outstanding < 0;
  const currentYear = new Date().getFullYear();
  const yearData = taxes.years.find((y) => y.year === currentYear);
  const bookedThisYear = taxes.by_year.find((y) => y.year === currentYear)?.booked_eur ?? 0;

  return (
    <ScrollView
      contentContainerStyle={styles.container}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
      {!taxes.tax_regime && outstanding === 0 && (
        <Card>
          <Hint>Belgian taxes are turned off for this profile.</Hint>
          <Button
            title="Edit the profile to turn them on"
            variant="ghost"
            onPress={() => router.push('/profile')}
          />
        </Card>
      )}

      <View style={styles.tiles}>
        <StatTile
          label={isCredit ? 'Credit' : 'Outstanding'}
          value={isCredit ? `${eur(Math.abs(outstanding))} in your favour` : eur(outstanding)}
          color={isCredit ? colors.green : outstanding > 0 ? colors.orange : undefined}
          detail={
            taxes.outstanding_usd !== null ? usd(Math.abs(taxes.outstanding_usd)) : 'rate unknown'
          }
        />
        <StatTile label="Booked this year" value={eur(bookedThisYear)} />
        <StatTile label="Settled (all time)" value={eur(taxes.settled_eur)} />
        <StatTile
          label="Exemption remaining"
          value={yearData ? eur(yearData.exemption_remaining_eur) : '—'}
          detail="this year"
        />
      </View>

      {outstanding !== 0 && (
        <Button
          title={isCredit ? 'Receive credit' : 'Settle'}
          variant="buy"
          disabled={!online}
          onPress={() => router.push('/settle')}
        />
      )}
      {!online && <Hint color={colors.orange}>Offline: taxes can&apos;t be settled.</Hint>}

      <Breakdown
        title="By tax"
        color={colors.blue}
        empty="Nothing booked yet."
        rows={Object.entries(taxes.by_type).map(([key, value]) => ({ key, value }))}
      />
      <Breakdown
        title="By year"
        color={colors.orange}
        empty="Nothing booked yet."
        rows={taxes.by_year.map((y) => ({
          key: String(y.year),
          value: y.booked_eur,
          detail: `settled ${eur(y.settled_eur)} · due ${eur(y.outstanding_eur)}`,
        }))}
      />
      <Breakdown
        title="Top assets"
        color={colors.cyan}
        empty="No asset taxed yet."
        rows={taxes.by_asset.slice(0, 10).map((a) => ({ key: a.symbol, value: a.booked_eur }))}
      />

      <SectionTitle>Current year ({currentYear})</SectionTitle>
      <Card>
        {!yearData ? (
          <EmptyState message="No capital gains data yet." />
        ) : (
          <>
            <Row label="Net gains" value={eur(yearData.net_gain_eur)} />
            <Row
              label="Exemption used"
              value={`${eur(yearData.exemption_used_eur)} of ${eur(yearData.exemption_total_eur)}`}
            />
            <Row label="Exemption remaining" value={eur(yearData.exemption_remaining_eur)} />
            <Row label="Complementary pile" value={eur(yearData.compl_available_eur)} />
            <Row label="Complementary used" value={eur(yearData.compl_used_eur)} />
            <Row label="Capital gains tax due" value={eur(yearData.cgt_due_eur)} />
            <Row label="Capital gains tax booked" value={eur(yearData.cgt_booked_eur)} />
            <Row label="Stock-exchange tax (TOB)" value={eur(yearData.tob_owed_eur)} />
          </>
        )}
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.md, gap: spacing.sm },
  tiles: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm },
  item: { gap: spacing.xs },
  track: { height: 6, borderRadius: 3, backgroundColor: colors.bgPressed, overflow: 'hidden' },
  fill: { height: 6, borderRadius: 3 },
  detail: { color: colors.textDim, fontFamily: fonts.mono, fontSize: 11 },
});
