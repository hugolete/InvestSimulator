import AsyncStorage from '@react-native-async-storage/async-storage';

const STORAGE_KEY = 'apiBaseUrl';

// Expo only inlines EXPO_PUBLIC_ variables when they are read with this exact dotted syntax.
export const DEFAULT_BASE_URL: string = process.env.EXPO_PUBLIC_API_URL ?? 'http://localhost:8000';
export const API_KEY: string = process.env.EXPO_PUBLIC_API_KEY ?? '';

let cached: string | null = null;

/** "192.168.1.50:8000/" -> "http://192.168.1.50:8000" */
export function normalizeBaseUrl(input: string): string {
  const trimmed = input.trim().replace(/\/+$/, '');
  if (!trimmed) return '';
  return /^https?:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
}

export async function getBaseUrl(): Promise<string> {
  if (cached === null) {
    cached = (await AsyncStorage.getItem(STORAGE_KEY)) || DEFAULT_BASE_URL;
  }
  return cached;
}

/** An empty value goes back to the URL from .env. */
export async function setBaseUrl(input: string): Promise<string> {
  const url = normalizeBaseUrl(input);
  if (url) {
    await AsyncStorage.setItem(STORAGE_KEY, url);
  } else {
    await AsyncStorage.removeItem(STORAGE_KEY);
  }
  cached = url || DEFAULT_BASE_URL;
  return cached;
}
