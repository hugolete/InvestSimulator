// The selected profile: replaces localStorage.profileId of the web app.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { createContext, type ReactNode, useCallback, useContext, useEffect, useState } from 'react';

const STORAGE_KEY = 'profileId';

interface ProfileState {
  /** null = no profile selected. */
  profileId: number | null;
  /** false while the stored ID is being read. */
  ready: boolean;
  selectProfile: (id: number) => void;
  clearProfile: () => void;
}

const Context = createContext<ProfileState | null>(null);

export function ProfileProvider({ children }: { children: ReactNode }) {
  const [profileId, setProfileId] = useState<number | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    AsyncStorage.getItem(STORAGE_KEY)
      .then((stored) => {
        const id = Number(stored);
        if (stored && Number.isInteger(id)) setProfileId(id);
      })
      .finally(() => setReady(true));
  }, []);

  const selectProfile = useCallback((id: number) => {
    setProfileId(id);
    AsyncStorage.setItem(STORAGE_KEY, String(id));
  }, []);

  // The query cache is kept: its keys hold the profile ID, and the picker needs it offline.
  const clearProfile = useCallback(() => {
    setProfileId(null);
    AsyncStorage.removeItem(STORAGE_KEY);
  }, []);

  return (
    <Context.Provider value={{ profileId, ready, selectProfile, clearProfile }}>
      {children}
    </Context.Provider>
  );
}

export function useProfileState() {
  const state = useContext(Context);
  if (!state) throw new Error('useProfileState needs a ProfileProvider');
  return state;
}
