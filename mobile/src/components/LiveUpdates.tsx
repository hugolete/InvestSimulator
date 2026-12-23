import { useLiveUpdates } from '@/queries/hooks';

/** Draws nothing. A component of its own, so that each poll doesn't re-render the whole app. */
export function LiveUpdates() {
  useLiveUpdates();
  return null;
}
