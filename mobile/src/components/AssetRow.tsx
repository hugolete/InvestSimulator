import { Star } from 'lucide-react-native';
import { memo } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { usd, usdPrice } from '@/domain/format';
import { colors, fonts, radius, spacing } from '@/theme/tokens';

import { PctBadge } from './ui';

export function StarButton({
  symbol,
  favorite,
  onPress,
  disabled,
}: {
  symbol: string;
  favorite: boolean;
  onPress: () => void;
  disabled?: boolean;
}) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={
        favorite ? `Remove ${symbol} from watchlist` : `Add ${symbol} to watchlist`
      }
      accessibilityState={{ selected: favorite, disabled }}
      disabled={disabled}
      hitSlop={8}
      onPress={onPress}
      style={[styles.star, disabled && styles.disabled]}>
      <Star
        size={20}
        color={favorite ? colors.orange : colors.textDim}
        fill={favorite ? colors.orange : 'transparent'}
      />
    </Pressable>
  );
}

interface Props {
  symbol: string;
  name: string;
  /** Second line under the name (quantity held, for a position). */
  detail?: string;
  price: number | undefined;
  /** Shown instead of the price (value of a position). */
  value?: number;
  change: number | undefined;
  onPress: (symbol: string) => void;
  star?: { favorite: boolean; onToggle: (symbol: string) => void; disabled: boolean };
}

export const AssetRow = memo(function AssetRow({
  symbol,
  name,
  detail,
  price,
  value,
  change,
  onPress,
  star,
}: Props) {
  return (
    <View style={styles.container}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`Open ${symbol}`}
        onPress={() => onPress(symbol)}
        style={({ pressed }) => [styles.row, pressed && styles.pressed]}>
        <View style={styles.badge}>
          <Text style={styles.badgeText}>{symbol.slice(0, 4)}</Text>
        </View>
        <View style={styles.names}>
          <Text style={styles.symbol}>{symbol}</Text>
          <Text style={styles.name} numberOfLines={1}>
            {name}
          </Text>
          {detail ? <Text style={styles.name}>{detail}</Text> : null}
        </View>
        <View style={styles.numbers}>
          {/* A price of 0 means "not loaded yet" on the server. */}
          <Text style={styles.price}>
            {value === undefined ? usdPrice(price || null) : usd(value)}
          </Text>
          <PctBadge value={change} />
        </View>
      </Pressable>
      {star && (
        <StarButton
          symbol={symbol}
          favorite={star.favorite}
          disabled={star.disabled}
          onPress={() => star.onToggle(symbol)}
        />
      )}
    </View>
  );
});

const styles = StyleSheet.create({
  container: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.bgCard,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.md,
  },
  row: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.md,
    padding: spacing.md,
  },
  pressed: { opacity: 0.7 },
  badge: {
    width: 44,
    height: 44,
    borderRadius: radius.sm,
    backgroundColor: colors.bgPressed,
    alignItems: 'center',
    justifyContent: 'center',
  },
  badgeText: { color: colors.cyan, fontFamily: fonts.bold, fontSize: 11 },
  names: { flex: 1 },
  symbol: { color: colors.text, fontFamily: fonts.semiBold, fontSize: 15 },
  name: { color: colors.textDim, fontFamily: fonts.regular, fontSize: 12 },
  numbers: { alignItems: 'flex-end' },
  price: { color: colors.text, fontFamily: fonts.mono, fontSize: 14 },
  star: { paddingVertical: spacing.md, paddingRight: spacing.md },
  disabled: { opacity: 0.4 },
});
