// Bottom tabs: they replace the web's sidebar.
import { Redirect, Tabs } from 'expo-router';
import { LayoutDashboard, Receipt, TrendingUp, User } from 'lucide-react-native';

import { AppHeader } from '@/components/AppHeader';
import { useProfileState } from '@/state/ProfileContext';
import { colors, fonts } from '@/theme/tokens';

export default function TabLayout() {
  const { profileId } = useProfileState();
  if (profileId === null) return <Redirect href="/" />;

  return (
    <Tabs
      screenOptions={{
        header: () => <AppHeader />,
        tabBarActiveTintColor: colors.cyan,
        tabBarInactiveTintColor: colors.textDim,
        tabBarLabelStyle: { fontFamily: fonts.semiBold },
      }}>
      <Tabs.Screen
        name="dashboard"
        options={{
          title: 'Dashboard',
          tabBarIcon: ({ color, size }) => <LayoutDashboard color={color as string} size={size} />,
        }}
      />
      <Tabs.Screen
        name="markets"
        options={{
          title: 'Markets',
          tabBarIcon: ({ color, size }) => <TrendingUp color={color as string} size={size} />,
        }}
      />
      <Tabs.Screen
        name="taxes"
        options={{
          title: 'Taxes',
          tabBarIcon: ({ color, size }) => <Receipt color={color as string} size={size} />,
        }}
      />
      <Tabs.Screen
        name="profile"
        options={{
          title: 'Profile',
          tabBarIcon: ({ color, size }) => <User color={color as string} size={size} />,
        }}
      />
    </Tabs>
  );
}
