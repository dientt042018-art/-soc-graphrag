type PreferenceKey = 'theme' | 'sidebar';

export function readPreference(key: PreferenceKey): string | null {
  try {
    return window.localStorage.getItem(`soc-graphrag:${key}`);
  } catch {
    return null;
  }
}

export function writePreference(key: PreferenceKey, value: string): void {
  try {
    window.localStorage.setItem(`soc-graphrag:${key}`, value);
  } catch {
    // The controls still work within the current tab when storage is blocked.
  }
}
