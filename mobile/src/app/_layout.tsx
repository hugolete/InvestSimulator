import { Inter_400Regular, Inter_600SemiBold, Inter_700Bold } from '@expo-google-fonts/inter';
import { JetBrainsMono_400Regular, JetBrainsMono_700Bold } from '@expo-google-fonts/jetbrains-mono';
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client';
import { useFonts } from 'expo-font';
import { DarkTheme, Stack, ThemeProvider } from 'expo-router';
import * as SplashScreen from 'expo-splash-screen';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { GestureHandlerRootView } from 'react-native-gesture-handler';

import { LiveUpdates } from '@/components/LiveUpdates';
import { ToastProvider } from '@/components/Toast';
import { createPersistOptions, createQueryClient, wireNativeSignals } from '@/queries/client';
import { ProfileProvider, useProfileState } from '@/state/ProfileContext';
import { colors, fonts } from '@/theme/tokens';

export { ErrorBoundary } from 'expo-router';

SplashScreen.preventAutoHideAsync();
wireNativeSignals();

const theme = {
  ...DarkTheme,
  colors: {
    ...DarkTheme.colors,
    primary: colors.blue,
    background: colors.bgMain,
    card: colors.bgCard,
    border: colors.border,
    text: colors.text,
  },
};

const modal = (title: string) => ({ title, presentation: 'modal' as const });

function RootStack() {
  const { ready: profileReady } = useProfileState();
  const [loaded, error] = useFonts({
    Inter_400Regular,
    Inter_600SemiBold,
    Inter_700Bold,
    JetBrainsMono_400Regular,
    JetBrainsMono_700Bold,
  });
  const ready = profileReady && (loaded || error !== null);

  useEffect(() => {
    if (ready) SplashScreen.hideAsync();
  }, [ready]);

  if (!ready) return null;

  return (
    <Stack screenOptions={{ headerTitleStyle: { fontFamily: fonts.semiBold } }}>
      <Stack.Screen name="index" options={{ title: 'InvestSimulator' }} />
      <Stack.Screen name="create-profile" options={{ title: 'New profile' }} />
      <Stack.Screen name="server" options={{ title: 'Server settings' }} />
      {/* The title is what iOS shows on the back button of the next screen. */}
      <Stack.Screen name="(tabs)" options={{ headerShown: false, title: 'Back' }} />
      <Stack.Screen name="asset/[symbol]" options={{ title: '' }} />
      <Stack.Screen name="trade/[symbol]" options={modal('Trade')} />
      <Stack.Screen name="order/[symbol]" options={modal('Protection order')} />
      <Stack.Screen name="settle" options={modal('Settle taxes')} />
      <Stack.Screen name="rename-profile" options={modal('Rename profile')} />
    </Stack>
  );
}

export default function RootLayout() {
  const [queryClient] = useState(createQueryClient);
  const [persistOptions] = useState(createPersistOptions);

  return (
    <PersistQueryClientProvider client={queryClient} persistOptions={persistOptions}>
      <ProfileProvider>
        <LiveUpdates />
        <ThemeProvider value={theme}>
          <StatusBar style="light" />
          {/* Needed by the chart's drag gesture. */}
          <GestureHandlerRootView>
            <ToastProvider>
              <RootStack />
            </ToastProvider>
          </GestureHandlerRootView>
        </ThemeProvider>
      </ProfileProvider>
    </PersistQueryClientProvider>
  );
}
