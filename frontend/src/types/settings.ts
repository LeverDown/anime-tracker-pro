import type { UserProfile } from '@/api/user';

export type PresetName = 'NEURAL_DARK' | 'CRYOGENIC' | 'SPECTRAL' | 'EUPHORIC' | 'OVERRIDE' | 'HAZARD';
export type Visibility = 'PUBLIC' | 'PRIVATE';

export interface NotificationPrefs {
  airingAlerts: boolean;
}

export interface AtmosphereConfig {
  url: string | null;
  parallax: boolean;
}

export interface SettingsState {
  activePreset: PresetName;
  glassmorphism: boolean;
  scanAnimations: boolean;
  profileVisibility: Visibility;
  listVisibility: Visibility;
  atmosphere: AtmosphereConfig;
  notifications: NotificationPrefs;
  customColor: string; // Hex code
  profile: UserProfile | null;
  isDirty: boolean;
  dirtyCount: number;
}
