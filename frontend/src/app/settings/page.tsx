"use client";
import React, { useState, useContext, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { AuthContext } from '../AuthContext';
import { SettingsSidebar, SettingsSectionId } from './SettingsSidebar';
import { VisualDNAPresets } from './VisualDNAPresets';
import { IdentityModule } from './IdentityModule';
import { AtmosphereOverride } from './AtmosphereOverride';
import { NotificationConfig } from './NotificationConfig';
import { SecurityProtocol } from './SecurityProtocol';
import { SettingsState, PresetName } from '@/types/settings';
import { hexToHSLString } from '@/utils/color';
import api from '@/api/client';
import { getUserProfile, updateProfile, getUserThemeSelection } from '@/api/user';
import styles from './settings.module.css';

const PRESET_COLORS: Record<PresetName, string> = {
  NEURAL_DARK: '#ff2d55',
  CRYOGENIC: '#00d4ff',
  SPECTRAL: '#ff6a00',
  EUPHORIC: '#b44fff',
  OVERRIDE: '#39ff14',
  HAZARD: '#ffaa00',
};

const INITIAL_STATE: SettingsState = {
  activePreset: 'NEURAL_DARK',
  glassmorphism: true,
  scanAnimations: true,
  profileVisibility: 'PUBLIC',
  listVisibility: 'PUBLIC',
  atmosphere: {
    url: null,
    parallax: false,
  },
  notifications: {
    airingAlerts: true,
  },
  customColor: '#00ff00',
  profile: null,
  isDirty: false,
  dirtyCount: 0
};

async function fetchSettingsSnapshot(username: string): Promise<SettingsState> {
  const [profile, themeData] = await Promise.all([
    getUserProfile(username),
    getUserThemeSelection(username),
  ]);
  const legacyMap: Record<string, PresetName> = {
    'Dark': 'NEURAL_DARK', 'Winter': 'CRYOGENIC', 'Halloween': 'SPECTRAL', 'White': 'EUPHORIC', 'Custom': 'OVERRIDE'
  };
  const preset = legacyMap[themeData.selection] || themeData.selection as PresetName;

  let cachedNotifications: { airingAlerts?: boolean } | null = null;
  let cachedUiPrefs: { glassmorphism?: boolean; scanAnimations?: boolean; parallax?: boolean } | null = null;
  try {
    const rawNotif = localStorage.getItem(`notifications_${username}`);
    if (rawNotif) cachedNotifications = JSON.parse(rawNotif);
  } catch {}
  try {
    const rawUi = localStorage.getItem(`ui_prefs_${username}`);
    if (rawUi) cachedUiPrefs = JSON.parse(rawUi);
  } catch {}

  return {
    ...INITIAL_STATE,
    profile,
    customColor: profile.theme_color || INITIAL_STATE.customColor,
    activePreset: preset || 'NEURAL_DARK',
    glassmorphism: cachedUiPrefs?.glassmorphism ?? INITIAL_STATE.glassmorphism,
    scanAnimations: cachedUiPrefs?.scanAnimations ?? INITIAL_STATE.scanAnimations,
    notifications: {
      airingAlerts: cachedNotifications?.airingAlerts ?? INITIAL_STATE.notifications.airingAlerts,
    },
    atmosphere: {
      url: profile.atmosphere_url || null,
      parallax: cachedUiPrefs?.parallax ?? INITIAL_STATE.atmosphere.parallax,
    },
    profileVisibility: profile.profile_visibility || (profile.is_public === false ? 'PRIVATE' : 'PUBLIC'),
    listVisibility: profile.list_visibility || (profile.list_is_public === false ? 'PRIVATE' : 'PUBLIC'),
  };
}

export default function SettingsPage() {
  const auth = useContext(AuthContext);
  const currentUser = auth?.user ?? null;
  const [state, setState] = useState<SettingsState>(INITIAL_STATE);
  const [activeSection, setActiveSection] = useState<SettingsSectionId>('visual-dna');
  const [saveMessage, setSaveMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [lastSavedState, setLastSavedState] = useState<Partial<SettingsState> | null>(null);

  const applyTheme = useCallback((preset: PresetName, customColor?: string) => {
    const color = preset === 'OVERRIDE' ? (customColor || state.customColor) : (PRESET_COLORS[preset] || PRESET_COLORS.NEURAL_DARK);
    document.documentElement.style.setProperty('--primary-color', color);
    document.documentElement.style.setProperty('--primary-hsl', hexToHSLString(color));
  }, [state.customColor]);

  // Sync theme live on preset change (Optimistic Update)
  useEffect(() => {
    applyTheme(state.activePreset);
    document.documentElement.style.setProperty('--glass-bg', state.glassmorphism ? 'rgba(21, 31, 46, 0.7)' : '#151f2e');
    document.documentElement.style.setProperty('--scan-line-opacity', state.scanAnimations ? '0.1' : '0');
    document.documentElement.style.setProperty('--parallax-attachment', state.atmosphere.parallax ? 'scroll' : 'fixed');
  }, [state.activePreset, state.customColor, state.glassmorphism, state.scanAnimations, state.atmosphere.parallax, applyTheme]);

  useEffect(() => {
    if (!currentUser) return;
    let active = true;
    fetchSettingsSnapshot(currentUser)
      .then((loadedState) => {
        if (!active) return;
        setState(loadedState);
        setLastSavedState(loadedState);
      })
      .catch(console.error);
    return () => { active = false; };
  }, [currentUser]);

  const loadSettingsData = useCallback(async () => {
    if (!currentUser) return;
    const loadedState = await fetchSettingsSnapshot(currentUser);
    setState(loadedState);
    setLastSavedState(loadedState);
  }, [currentUser]);

  const updateState = useCallback((patch: Partial<SettingsState>) => {
    setSaveMessage(null);
    setState(prev => {
      const newState = { ...prev, ...patch, isDirty: true };
      return { ...newState, dirtyCount: newState.isDirty ? prev.dirtyCount + 1 : 0 };
    });
  }, []);

  const handleSave = async () => {
    if (!auth?.user) return;
    setSaveMessage(null);
    try {
      const activeColor = state.activePreset === 'OVERRIDE' ? state.customColor : PRESET_COLORS[state.activePreset];
      
      await api.post('/user/theme/selection', { username: auth.user, selection: state.activePreset });
      await updateProfile({
        username: auth.user,
        theme_color: activeColor,
        is_public: state.profileVisibility === 'PUBLIC',
        list_is_public: state.listVisibility === 'PUBLIC',
      });

      localStorage.setItem(`theme_color_${auth.user}`, activeColor);
      localStorage.setItem(`notifications_${auth.user}`, JSON.stringify(state.notifications));
      localStorage.setItem(
        `ui_prefs_${auth.user}`,
        JSON.stringify({
          glassmorphism: state.glassmorphism,
          scanAnimations: state.scanAnimations,
          parallax: state.atmosphere.parallax,
        })
      );
      localStorage.removeItem(`visibility_${auth.user}`);
      localStorage.removeItem(`atmosphere_${auth.user}`);
      window.dispatchEvent(new CustomEvent('anihub:prefs-updated'));

      const savedSnapshot = { ...state, isDirty: false, dirtyCount: 0 };
      setState(savedSnapshot);
      setLastSavedState(savedSnapshot);
      setSaveMessage({ kind: 'ok', text: 'SYSTEM_SYNC_COMPLETE // CONFIGURATION_SAVED' });
    } catch (err) {
      console.error("SAVE_FAILED", err);
      setSaveMessage({ kind: 'err', text: 'SYSTEM_SYNC_FAILURE // UNABLE TO SAVE CONFIGURATION' });
    }
  };

  const handleDiscard = () => {
    setSaveMessage(null);
    if (lastSavedState) {
      setState({ ...lastSavedState as SettingsState, isDirty: false, dirtyCount: 0 });
    }
  };

  if (auth?.loading) {
    return (
      <div className={`${styles.settingsPage} settings-page rds-hatch`} style={{ padding: '48px', fontFamily: 'var(--font-mono)', fontSize: '12px' }}>
        SYNCHRONIZING_IDENTITY // STANDBY...
      </div>
    );
  }

  if (!auth?.user) {
    return (
      <div className={`${styles.settingsPage} settings-page rds-hatch`} style={{ padding: '48px', fontFamily: 'var(--font-mono)', fontSize: '12px' }}>
        PLEASE INITIALIZE SESSION TO ACCESS SETTINGS.
      </div>
    );
  }

  return (
    <div className={`${styles.settingsPage} settings-page rds-hatch`}>
      <header style={{
        padding: '16px 20px 12px',
        borderBottom: '1px solid var(--s-border)',
        display: 'flex',
        flexWrap: 'wrap',
        gap: '10px',
        justifyContent: 'space-between',
        alignItems: 'flex-end',
        background: 'var(--s-bg2)'
      }}>
        <div>
          <h1 style={{ fontSize: '22px', fontWeight: 800, letterSpacing: '0.06em', color: 'var(--s-text-hi)', margin: 0 }}>
            <span style={{ color: 'var(--s-accent)' }}>{"//"}</span> SYSTEM_SETTINGS
          </h1>
          <div style={{ fontSize: '11px', color: 'var(--s-text-lo)', letterSpacing: '0.12em', marginTop: '6px', fontWeight: 500 }}>
            USER_PREFERENCE_OVERRIDE // READY
          </div>
        </div>

        <div style={{ display: 'flex', gap: '24px', alignItems: 'center' }}>
          <div style={{ display: 'flex', gap: '20px', fontSize: '11px', fontWeight: 600, color: 'var(--s-text-md)', letterSpacing: '0.08em' }}>
            <span>⚙ SYS // CONFIG_ACTIVE</span>
            <span>◉ SECTOR // CORE_IDENTITY</span>
          </div>
        </div>
      </header>

      <AnimatePresence>
        {state.isDirty && (
          <motion.div 
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            style={{ padding: '0 20px', marginTop: '8px', overflow: 'hidden' } as React.CSSProperties}
          >
            <div style={{
              background: 'rgba(255,45,85,0.08)',
              border: '1px solid var(--s-accent-mid)',
              padding: '7px 14px',
              display: 'flex',
              flexWrap: 'wrap',
              gap: '8px',
              justifyContent: 'space-between',
              alignItems: 'center'
            }}>
              <div style={{ fontSize: '11px', fontWeight: 700, color: 'var(--s-accent)', letterSpacing: '0.08em' }}>
                ⚡ UNSAVED_CHANGES_DETECTED // {state.dirtyCount} PARAMETERS MODIFIED
              </div>
              <div style={{ display: 'flex', gap: '10px' }}>
                <button 
                  onClick={handleDiscard}
                  style={{ background: 'transparent', border: '1px solid var(--s-border)', color: 'var(--s-text-md)', padding: '6px 12px', fontSize: '11px', fontWeight: 600, cursor: 'pointer' }}
                >
                  DISCARD //
                </button>
                <button 
                  onClick={handleSave}
                  style={{ background: 'var(--s-accent)', color: 'var(--s-text-hi)', border: 'none', padding: '6px 12px', fontSize: '11px', fontWeight: 700, cursor: 'pointer' }}
                >
                  APPLY_CHANGES //
                </button>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {saveMessage && (
        <div style={{ padding: '8px 20px 0' }}>
          <div
            role="status"
            style={{
              padding: '8px 14px',
              fontSize: '11px',
              fontWeight: 700,
              letterSpacing: '0.06em',
              border: `1px solid ${saveMessage.kind === 'ok' ? 'var(--s-accent-mid)' : 'var(--accent-crimson, #ef4444)'}`,
              background: saveMessage.kind === 'ok' ? 'rgba(0, 212, 255, 0.08)' : 'rgba(239, 68, 68, 0.1)',
              color: saveMessage.kind === 'ok' ? 'var(--s-text-hi)' : 'var(--accent-crimson, #ef4444)',
            }}
          >
            {saveMessage.text}
          </div>
        </div>
      )}

      <div className={styles.layout}>
        <SettingsSidebar activeSection={activeSection} onSelect={setActiveSection} />
        <main className={styles.main}>
          <div className={styles.grid2}>
            <VisualDNAPresets 
              activePreset={state.activePreset}
              onPresetChange={(p) => updateState({ activePreset: p })}
              customColor={state.customColor}
              setCustomColor={(c) => updateState({ customColor: c })}
              glassmorphism={state.glassmorphism}
              setGlassmorphism={(v) => updateState({ glassmorphism: v })}
              scanAnimations={state.scanAnimations}
              setScanAnimations={(v) => updateState({ scanAnimations: v })}
            />
            <IdentityModule 
              username={state.profile?.username || auth?.user || 'USER'}
              profile={state.profile}
              visibility={state.profileVisibility}
              setVisibility={(v) => updateState({ profileVisibility: v })}
              listVisibility={state.listVisibility}
              setListVisibility={(v) => updateState({ listVisibility: v })}
              onProfileUpdate={(newProfile) => setState(prev => ({ ...prev, profile: newProfile }))}
            />
          </div>
          <div className={styles.grid3}>
            <AtmosphereOverride 
              username={auth?.user || ''}
              config={state.atmosphere}
              onChange={(c) => updateState({ atmosphere: c })}
            />
            <NotificationConfig 
              prefs={state.notifications}
              onChange={(p) => updateState({ notifications: p })}
            />
            <SecurityProtocol 
              username={auth?.user || ""}
              onSync={loadSettingsData}
              onLogout={() => auth?.logout()}
            />
          </div>
        </main>
      </div>

      <footer style={{
        minHeight: '32px',
        background: 'var(--s-bg2)',
        borderTop: '1px solid var(--s-border)',
        display: 'flex',
        flexWrap: 'wrap',
        gap: '6px 16px',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '6px 16px',
        fontSize: '10px',
        fontWeight: 500,
        letterSpacing: '0.08em',
        color: 'var(--s-text-lo)',
        flexShrink: 0
      }}>
        <div>
          CONFIG_SESSION // ACTIVE — {state.dirtyCount} UNSAVED PARAMETERS
        </div>
        <div>
          ANIHUB v2.4.1 // BUILD_A1F2C9 // SYS: NOMINAL <span className={styles.cursor}>▋</span>
        </div>
      </footer>
    </div>
  );
}
