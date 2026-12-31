"use client";
import React from 'react';
import styles from './settings.module.css';

export type SettingsSectionId =
  | 'visual-dna'
  | 'identity'
  | 'atmosphere'
  | 'notifications'
  | 'security'
  | 'danger-zone';

interface SidebarItemProps {
  id: SettingsSectionId;
  label: string;
  icon: string;
  active?: boolean;
  onSelect: (id: SettingsSectionId) => void;
}

const SidebarItem: React.FC<SidebarItemProps> = ({ id, label, icon, active, onSelect }) => (
  <button
    type="button"
    onClick={() => {
      onSelect(id);
      document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }}
    className={`${styles.sidebarItem} ${active ? styles.sidebarItemActive : ''}`}
  >
    <span aria-hidden="true" style={{ fontSize: '12px' }}>{icon}</span>
    <span>{label}</span>
  </button>
);

interface SettingsSidebarProps {
  activeSection?: SettingsSectionId;
  onSelect?: (id: SettingsSectionId) => void;
}

export const SettingsSidebar: React.FC<SettingsSidebarProps> = ({
  activeSection = 'visual-dna',
  onSelect = () => {},
}) => {
  return (
    <aside className={styles.sidebar}>
      <div className={styles.sidebarGroupLabel}>
        CORE_MODULES //
      </div>
      <SidebarItem id="visual-dna" label="VISUAL_DNA" icon="◈" active={activeSection === 'visual-dna'} onSelect={onSelect} />
      <SidebarItem id="identity" label="IDENTITY" icon="◉" active={activeSection === 'identity'} onSelect={onSelect} />
      <SidebarItem id="atmosphere" label="ATMOSPHERE" icon="☁" active={activeSection === 'atmosphere'} onSelect={onSelect} />
      <SidebarItem id="notifications" label="NOTIFICATIONS" icon="🔔" active={activeSection === 'notifications'} onSelect={onSelect} />

      <div className={`${styles.sidebarGroupLabel} ${styles.sidebarGroupGap}`}>
        SECURITY //
      </div>
      <SidebarItem id="security" label="AUTH_PROTOCOL" icon="⊕" active={activeSection === 'security'} onSelect={onSelect} />
      <SidebarItem id="danger-zone" label="DANGER_ZONE" icon="⚠" active={activeSection === 'danger-zone'} onSelect={onSelect} />

      <div className={styles.sidebarMeta}>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '9px', marginBottom: '4px' }}>
          <span style={{ color: 'var(--s-text-lo)' }}>VERSION //</span>
          <span style={{ color: 'var(--s-accent)' }}>v2.4.1</span>
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '9px' }}>
          <span style={{ color: 'var(--s-text-lo)' }}>BUILD //</span>
          <span style={{ color: 'var(--s-text-md)' }}>A1F2C9</span>
        </div>
      </div>
    </aside>
  );
};
