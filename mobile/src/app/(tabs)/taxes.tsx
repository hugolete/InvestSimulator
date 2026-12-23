// Web "/dashboard/taxes", split in four panes: six wide tables don't fit a phone.
import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { Pending } from '@/components/states';
import { Disposals, Ledger, Settlements } from '@/components/taxes/History';
import { Overview } from '@/components/taxes/Overview';
import { Segmented } from '@/components/ui';
import { useTaxes } from '@/queries/hooks';
import { spacing } from '@/theme/tokens';

type Pane = 'overview' | 'ledger' | 'disposals' | 'settlements';

const PANES: { value: Pane; label: string }[] = [
  { value: 'overview', label: 'Overview' },
  { value: 'ledger', label: 'Ledger' },
  { value: 'disposals', label: 'Disposals' },
  { value: 'settlements', label: 'Settlements' },
];

export default function Taxes() {
  const taxes = useTaxes();
  const [pane, setPane] = useState<Pane>('overview');
  // Shared by the ledger and the disposals, like on the web.
  const [year, setYear] = useState<number | null>(null);

  if (!taxes.data) return <Pending query={taxes} />;

  return (
    <View style={styles.screen}>
      <View style={styles.panes}>
        <Segmented options={PANES} value={pane} onChange={setPane} />
      </View>
      {pane === 'overview' && <Overview taxes={taxes.data} />}
      {pane === 'ledger' && <Ledger taxes={taxes.data} year={year} onYear={setYear} />}
      {pane === 'disposals' && <Disposals taxes={taxes.data} year={year} onYear={setYear} />}
      {pane === 'settlements' && <Settlements taxes={taxes.data} />}
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  panes: { paddingHorizontal: spacing.md, paddingTop: spacing.md },
});
