// Line chart with a press-and-drag crosshair, drawn with react-native-svg.
import { useMemo, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { GestureDetector, usePanGesture } from 'react-native-gesture-handler';
import Svg, { Circle, Line, Path } from 'react-native-svg';

import {
  type ChartPoint,
  downsample,
  linePath,
  nearestIndex,
  priceRange,
  xAt,
  yAt,
} from '@/domain/chart';
import { dateTime, shortDate, time, usdPrice } from '@/domain/format';
import { colors, fonts, spacing } from '@/theme/tokens';

const HEIGHT = 220;
const INTRADAY = ['1h', '12h', '1d'];
// Sideways distance after which a drag belongs to the chart until the finger is lifted. It is
// below the 8 dp Android needs to start a scroll or a pull-to-refresh, so the chart wins unless
// the swipe is clearly vertical.
const DRAG_LOCK: [number, number] = [-5, 5];

export function PriceChart({
  data,
  color,
  period,
}: {
  data: ChartPoint[];
  color: string;
  period: string;
}) {
  const [width, setWidth] = useState(0);
  const [active, setActive] = useState<number | null>(null);

  const points = useMemo(() => downsample(data), [data]);
  const path = useMemo(() => (width ? linePath(points, width, HEIGHT) : ''), [points, width]);
  const { min, max } = useMemo(() => priceRange(points), [points]);

  const pick = (event: { x: number }) => setActive(nearestIndex(event.x, width, points.length));
  const pan = usePanGesture({
    testID: 'price-chart',
    // The callbacks set React state, so they run in JavaScript.
    runOnJS: true,
    disableReanimated: true,
    activeOffsetX: DRAG_LOCK,
    onBegin: pick,
    onUpdate: pick,
    // Also called when a vertical swipe hands the touch to the page.
    onFinalize: () => setActive(null),
  });

  if (points.length === 0) return <Text style={styles.empty}>No price data for this period.</Text>;

  const point = active === null ? null : points[Math.min(active, points.length - 1)];
  const x = active === null ? 0 : xAt(active, points.length, width);
  const label = INTRADAY.includes(period) ? time : shortDate;

  return (
    <View>
      <View style={styles.readout}>
        <Text style={styles.readoutText}>
          {point ? dateTime(point.timestamp) : `High ${usdPrice(max)}`}
        </Text>
        <Text style={styles.readoutText}>
          {point ? usdPrice(point.close) : `Low ${usdPrice(min)}`}
        </Text>
      </View>
      <GestureDetector gesture={pan}>
        <View
          accessibilityLabel="Price chart"
          // Android removes views that only do layout, and the gesture needs a real one.
          collapsable={false}
          style={styles.plot}
          onLayout={(event) => setWidth(event.nativeEvent.layout.width)}>
          {width > 0 && (
            <Svg width={width} height={HEIGHT} pointerEvents="none">
              {[0.25, 0.5, 0.75].map((ratio) => (
                <Line
                  key={ratio}
                  x1={0}
                  x2={width}
                  y1={HEIGHT * ratio}
                  y2={HEIGHT * ratio}
                  stroke={colors.border}
                  strokeDasharray="3 3"
                />
              ))}
              <Path d={path} stroke={color} strokeWidth={2} fill="none" />
              {point && (
                <>
                  <Line x1={x} x2={x} y1={0} y2={HEIGHT} stroke={colors.textDim} />
                  <Circle
                    cx={x}
                    cy={yAt(point.close, min, max, HEIGHT)}
                    r={5}
                    fill={color}
                    stroke={colors.text}
                    strokeWidth={2}
                  />
                </>
              )}
            </Svg>
          )}
        </View>
      </GestureDetector>
      <View style={styles.axis}>
        {[0, Math.floor((points.length - 1) / 2), points.length - 1].map((index, position) => (
          <Text key={position} style={styles.axisText}>
            {label(points[index].timestamp)}
          </Text>
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  plot: { height: HEIGHT },
  readout: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: spacing.sm },
  readoutText: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 12 },
  axis: { flexDirection: 'row', justifyContent: 'space-between', marginTop: spacing.xs },
  axisText: { color: colors.textDim, fontFamily: fonts.regular, fontSize: 11 },
  empty: {
    height: HEIGHT,
    color: colors.textDim,
    fontFamily: fonts.regular,
    textAlign: 'center',
    textAlignVertical: 'center',
  },
});
