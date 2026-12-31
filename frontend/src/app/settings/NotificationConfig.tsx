"use client";
import React from 'react';
import { SpecRow, HUDToggle } from '@/components/UI';
import { NotificationPrefs } from '@/types/settings';

interface NotificationConfigProps {
  prefs: NotificationPrefs;
  onChange: (prefs: NotificationPrefs) => void;
}

export const NotificationConfig: React.FC<NotificationConfigProps> = ({ prefs, onChange }) => {
  return (
    <section id="notifications" className="sector">
      <div className="sector-header">
        <div className="sector-title">🔔 NOTIFICATION_CONFIG //</div>
        <div className="sector-status">{prefs.airingAlerts ? '1 ACTIVE CHANNEL' : 'MUTED'}</div>
      </div>
      <div className="sector-body">
        <div style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          padding: '8px 0',
          borderBottom: '1px solid rgba(255,45,85,0.08)'
        }}>
          <div style={{ flex: 1 }}>
            <div style={{ fontSize: '11px', fontWeight: 600, letterSpacing: '0.06em', color: 'var(--s-text-hi)' }}>AIRING_ALERTS {'//'}</div>
            <div style={{ fontSize: '10px', color: 'var(--s-text-md)', marginTop: '2px', fontWeight: 400 }}>
              Live SSE notifications for upcoming episode broadcasts
            </div>
          </div>
          <HUDToggle value={prefs.airingAlerts} onChange={(v) => onChange({ ...prefs, airingAlerts: v })} />
        </div>

        <div style={{ marginTop: '10px', paddingTop: '10px' }}>
          <SpecRow label="DELIVERY_MODE" value={<span style={{ color: 'var(--s-accent)' }}>IN_APP (SSE)</span>} />
        </div>
      </div>
    </section>
  );
};
