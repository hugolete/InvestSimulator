// Replaces the web's alert(): a message at the bottom that goes away on its own.
import * as Haptics from 'expo-haptics';
import { createContext, type ReactNode, useCallback, useContext, useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { colors, fonts, radius, spacing } from '@/theme/tokens';

type Kind = 'success' | 'error';
type Show = (message: string, kind?: Kind) => void;

const Context = createContext<Show>(() => {});
export const useToast = () => useContext(Context);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<{ message: string; kind: Kind } | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  const show = useCallback<Show>((message, kind = 'success') => {
    setToast({ message, kind });
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setToast(null), 4000);
    Haptics.notificationAsync(
      kind === 'success'
        ? Haptics.NotificationFeedbackType.Success
        : Haptics.NotificationFeedbackType.Error,
    )?.catch(() => {});
  }, []);

  return (
    <Context.Provider value={show}>
      {children}
      {toast && (
        <View pointerEvents="none" style={styles.wrapper}>
          <Text
            accessibilityRole="alert"
            style={[
              styles.toast,
              { backgroundColor: toast.kind === 'success' ? colors.green : colors.red },
            ]}>
            {toast.message}
          </Text>
        </View>
      )}
    </Context.Provider>
  );
}

const styles = StyleSheet.create({
  wrapper: { position: 'absolute', left: spacing.md, right: spacing.md, bottom: 96 },
  toast: {
    color: colors.text,
    fontFamily: fonts.semiBold,
    fontSize: 14,
    textAlign: 'center',
    padding: spacing.md,
    borderRadius: radius.md,
    overflow: 'hidden',
  },
});
