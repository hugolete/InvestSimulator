// Markets (web: the sidebar).
import { router } from 'expo-router';
import { useCallback, useMemo, useState } from 'react';
import { RefreshControl, SectionList, StyleSheet, Text, TextInput, View } from 'react-native';

import { AssetRow } from '@/components/AssetRow';
import { EmptyState, Pending } from '@/components/states';
import { useToast } from '@/components/Toast';
import { marketSections } from '@/domain/portfolio';
import {
  useAllPrices,
  useAssets,
  useFavorites,
  usePerformances,
  useRefresh,
} from '@/queries/hooks';
import { useToggleFavorite } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, fonts, radius, spacing } from '@/theme/tokens';

export default function Markets() {
  const [search, setSearch] = useState('');
  const assets = useAssets();
  const prices = useAllPrices().data;
  const changes = usePerformances().data;
  const favorites = useFavorites().data;
  const { mutate } = useToggleFavorite();
  const toast = useToast();
  const online = useOnline();
  const { refreshing, refresh } = useRefresh();

  const sections = useMemo(
    () => marketSections(assets.data ?? [], favorites ?? [], search),
    [assets.data, favorites, search],
  );

  const open = useCallback(
    (symbol: string) => router.push({ pathname: '/asset/[symbol]', params: { symbol } }),
    [],
  );
  const toggle = useCallback(
    (symbol: string) =>
      mutate(
        { symbol, favorite: !favorites?.includes(symbol) },
        { onError: (error) => toast(error.message, 'error') },
      ),
    [favorites, mutate, toast],
  );

  if (!assets.data) return <Pending query={assets} />;

  return (
    <View style={styles.screen}>
      <TextInput
        accessibilityLabel="Search an asset"
        placeholder="Search an asset"
        placeholderTextColor={colors.textDim}
        value={search}
        onChangeText={setSearch}
        autoCorrect={false}
        clearButtonMode="while-editing"
        style={styles.search}
      />
      <SectionList
        sections={sections}
        keyExtractor={(item) => item.symbol}
        contentContainerStyle={styles.list}
        keyboardShouldPersistTaps="handled"
        stickySectionHeadersEnabled={false}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}
        renderSectionHeader={({ section }) => (
          <Text accessibilityRole="header" style={styles.section}>
            {section.title}
          </Text>
        )}
        renderSectionFooter={({ section }) =>
          section.data.length === 0 ? (
            <EmptyState
              message={section.title === 'Watchlist' ? 'Tap a star to add an asset.' : 'No asset.'}
            />
          ) : null
        }
        renderItem={({ item }) => (
          <AssetRow
            symbol={item.symbol}
            name={item.name}
            price={prices?.[item.symbol] ?? item.price}
            change={changes?.[item.symbol]}
            onPress={open}
            star={{
              favorite: favorites?.includes(item.symbol) ?? false,
              onToggle: toggle,
              disabled: !online,
            }}
          />
        )}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  search: {
    margin: spacing.md,
    marginBottom: 0,
    minHeight: 48,
    paddingHorizontal: spacing.md,
    color: colors.text,
    fontFamily: fonts.regular,
    backgroundColor: colors.bgPressed,
    borderColor: colors.inputBorder,
    borderWidth: 1,
    borderRadius: radius.sm,
  },
  list: { padding: spacing.md, gap: spacing.sm },
  section: { color: colors.text, fontFamily: fonts.bold, fontSize: 16, marginTop: spacing.sm },
});
