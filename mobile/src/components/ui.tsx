// Small building blocks shared by the screens.
import type { ReactNode } from 'react';
import {
  Pressable,
  type StyleProp,
  StyleSheet,
  Text,
  TextInput,
  type TextInputProps,
  View,
  type ViewStyle,
} from 'react-native';

import { pct } from '@/domain/format';
import { colors, fonts, radius, spacing } from '@/theme/tokens';

/** Green for a gain, red for a loss. */
export const tone = (value: number | null | undefined) =>
  value === null || value === undefined ? colors.textMuted : value < 0 ? colors.red : colors.green;

export function Card({ children, style }: { children: ReactNode; style?: StyleProp<ViewStyle> }) {
  return <View style={[styles.card, style]}>{children}</View>;
}

export function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <Text accessibilityRole="header" style={styles.section}>
      {children}
    </Text>
  );
}

export function Hint({ children, color }: { children: ReactNode; color?: string }) {
  return <Text style={[styles.hint, color ? { color } : null]}>{children}</Text>;
}

/** Label on the left, amount on the right. */
export function Row({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <View style={styles.row}>
      <Text style={styles.label}>{label}</Text>
      <Text style={[styles.value, color ? { color } : null]}>{value}</Text>
    </View>
  );
}

export function StatTile({
  label,
  value,
  detail,
  color,
  detailColor,
  onPress,
}: {
  label: string;
  value: string;
  detail?: string;
  color?: string;
  detailColor?: string;
  onPress?: () => void;
}) {
  return (
    <Pressable
      accessibilityRole={onPress ? 'button' : undefined}
      disabled={!onPress}
      onPress={onPress}
      style={({ pressed }) => [styles.card, styles.tile, pressed && styles.pressed]}>
      <Text style={styles.label}>{label}</Text>
      <Text style={[styles.big, color ? { color } : null]} numberOfLines={1} adjustsFontSizeToFit>
        {value}
      </Text>
      {detail ? (
        <Text style={[styles.hint, detailColor ? { color: detailColor } : null]}>{detail}</Text>
      ) : null}
    </Pressable>
  );
}

export function PctBadge({ value }: { value: number | undefined }) {
  return (
    <Text style={[styles.pct, { color: tone(value) }]}>
      {value === undefined ? '' : value < 0 ? '▼ ' : '▲ '}
      {pct(value)}
    </Text>
  );
}

export function Field({
  label,
  action,
  ...props
}: TextInputProps & { label: string; action?: { title: string; onPress: () => void } }) {
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <View style={styles.inputRow}>
        <TextInput
          accessibilityLabel={label}
          placeholderTextColor={colors.textDim}
          {...props}
          style={styles.input}
        />
        {action && (
          <Pressable
            accessibilityRole="button"
            onPress={action.onPress}
            style={({ pressed }) => [styles.action, pressed && styles.pressed]}>
            <Text style={styles.actionText}>{action.title}</Text>
          </Pressable>
        )}
      </View>
    </View>
  );
}

/** One choice out of a few, on one line. `wrap` lets long lists take several lines. */
export function Segmented<T extends string | number | null>({
  options,
  value,
  onChange,
  wrap = false,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
  wrap?: boolean;
}) {
  return (
    <View style={[styles.segments, wrap && styles.wrap]}>
      {options.map((option) => {
        const selected = option.value === value;
        return (
          <Pressable
            key={String(option.value)}
            accessibilityRole="button"
            accessibilityState={{ selected }}
            onPress={() => onChange(option.value)}
            style={[styles.segment, !wrap && styles.grow, selected && styles.selected]}>
            <Text
              numberOfLines={1}
              adjustsFontSizeToFit={!wrap}
              style={[styles.segmentText, selected && styles.selectedText]}>
              {option.label}
            </Text>
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.bgCard,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.md,
    gap: spacing.sm,
  },
  tile: { flexGrow: 1, flexBasis: '45%', gap: spacing.xs },
  pressed: { opacity: 0.7 },
  section: { color: colors.text, fontFamily: fonts.bold, fontSize: 16, marginTop: spacing.sm },
  hint: { color: colors.textDim, fontFamily: fonts.regular, fontSize: 13 },
  row: { flexDirection: 'row', justifyContent: 'space-between', gap: spacing.md },
  label: { color: colors.textMuted, fontFamily: fonts.semiBold, fontSize: 13 },
  value: { color: colors.text, fontFamily: fonts.mono, fontSize: 14, flexShrink: 1 },
  big: { color: colors.text, fontFamily: fonts.monoBold, fontSize: 20 },
  pct: { fontFamily: fonts.mono, fontSize: 13 },
  field: { gap: spacing.xs },
  inputRow: { flexDirection: 'row', gap: spacing.sm },
  input: {
    flex: 1,
    minHeight: 48,
    paddingHorizontal: spacing.md,
    color: colors.text,
    fontFamily: fonts.mono,
    backgroundColor: colors.bgPressed,
    borderColor: colors.inputBorder,
    borderWidth: 1,
    borderRadius: radius.sm,
  },
  action: {
    justifyContent: 'center',
    paddingHorizontal: spacing.md,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.inputBorder,
  },
  actionText: { color: colors.cyan, fontFamily: fonts.semiBold, fontSize: 13 },
  segments: { flexDirection: 'row', gap: spacing.xs },
  wrap: { flexWrap: 'wrap' },
  segment: {
    minHeight: 36,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: spacing.sm,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.bgCard,
  },
  // After `segment`, to override its padding: 8 periods must fit on a 360 dp screen.
  grow: { flex: 1, paddingHorizontal: 2 },
  selected: { backgroundColor: colors.blue, borderColor: colors.blue },
  segmentText: { color: colors.textMuted, fontFamily: fonts.semiBold, fontSize: 12 },
  selectedText: { color: colors.text },
});
