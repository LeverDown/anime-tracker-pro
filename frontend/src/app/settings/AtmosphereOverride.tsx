"use client";
import React, { useRef, useState } from 'react';
import { SpecRow, HUDToggle } from '@/components/UI';
import { AtmosphereConfig } from '@/types/settings';
import { uploadImage, updateProfile } from '@/api/user';
import { BACKEND_URL } from '@/api/client';

interface AtmosphereOverrideProps {
  username: string;
  config: AtmosphereConfig;
  onChange: (config: AtmosphereConfig) => void;
}

export const AtmosphereOverride: React.FC<AtmosphereOverrideProps> = ({ username, config, onChange }) => {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const applyCustomBg = (url: string | null) => {
    if (url) {
      const base = url.startsWith('/') ? `${BACKEND_URL}${url}` : url;
      document.documentElement.style.setProperty('--custom-bg', `url(${base}?t=${Date.now()})`);
      if (username) localStorage.setItem(`theme_bg_${username}`, url);
    } else {
      document.documentElement.style.setProperty('--custom-bg', 'none');
      if (username) localStorage.removeItem(`theme_bg_${username}`);
    }
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !username) return;
    setErrorMsg(null);
    setBusy(true);
    try {
      const uploadRes = await uploadImage(file);
      await updateProfile({ username, atmosphere_url: uploadRes.url });
      applyCustomBg(uploadRes.url);
      onChange({ ...config, url: uploadRes.url });
    } catch {
      setErrorMsg('UPLOAD_FAILED // USE PNG, JPG, GIF OR WEBP UNDER 5MB.');
    } finally {
      setBusy(false);
      e.target.value = '';
    }
  };

  const handleReset = async () => {
    if (!username) return;
    setErrorMsg(null);
    setBusy(true);
    try {
      await updateProfile({ username, atmosphere_url: '' });
      applyCustomBg(null);
      onChange({ url: null, parallax: false });
    } catch {
      setErrorMsg('RESET_FAILED // UNABLE TO CLEAR ATMOSPHERE.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section id="atmosphere" className="sector">
      <div className="sector-header">
        <div className="sector-title">☁ ATMOSPHERE_OVERRIDE //</div>
        <div className="sector-status">{config.url ? 'ATMOSPHERE_LOCKED' : 'NO_ATMOSPHERE_LOADED'}</div>
      </div>
      <div className="sector-body">
        <div
          onClick={() => !busy && fileInputRef.current?.click()}
          style={{
            width: '100%',
            aspectRatio: '16/7',
            background: config.url
              ? `url(${config.url.startsWith('/') ? `${BACKEND_URL}${config.url}` : config.url}) center/cover`
              : 'var(--s-bg)',
            border: `1px ${config.url ? 'solid' : 'dashed'} var(--s-border)`,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: '6px',
            cursor: busy ? 'wait' : 'pointer',
            marginBottom: '10px',
            position: 'relative',
            overflow: 'hidden'
          }} className="atmos-drop-hover">
          <input
            type="file"
            ref={fileInputRef}
            style={{ display: 'none' }}
            onChange={handleFileChange}
            accept="image/png,image/jpeg,image/webp,image/gif"
          />
          {busy ? (
            <span style={{ fontSize: '11px', fontWeight: 700, color: 'var(--s-accent)' }}>UPLOADING // STANDBY...</span>
          ) : config.url ? (
            <>
              <span style={{ fontSize: '11px', fontWeight: 700, color: 'var(--s-accent)', textShadow: '0 0 6px #000' }}>ATMOSPHERE_ACTIVE {'// LOADED'}</span>
              <div style={{ fontSize: '9px', color: 'var(--s-text-hi)', textShadow: '0 0 6px #000' }}>CLICK TO REPLACE IMAGE</div>
            </>
          ) : (
            <>
              <span style={{ fontSize: '26px', color: 'var(--s-text-lo)' }}>⬆</span>
              <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--s-text-md)' }}>UPLOAD BACKGROUND IMAGE {'//'}</div>
              <div style={{ fontSize: '9px', color: 'var(--s-text-lo)' }}>PNG / JPG / WEBP / GIF — MAX 5MB</div>
            </>
          )}
        </div>

        {errorMsg && (
          <div style={{ fontSize: '10px', color: 'var(--accent-crimson, #ef4444)', marginBottom: '8px' }}>
            {errorMsg}
          </div>
        )}

        <div style={{ display: 'flex', gap: '6px', marginBottom: '10px' }}>
          <button
            type="button"
            disabled={busy}
            onClick={() => fileInputRef.current?.click()}
            style={{
              flex: 1,
              border: '1px solid var(--s-border)',
              background: 'transparent',
              color: 'var(--s-text-md)',
              fontSize: '11px',
              fontWeight: 700,
              padding: '8px 16px',
              letterSpacing: '0.08em',
              cursor: busy ? 'not-allowed' : 'pointer',
              transition: 'all 0.12s'
            }} className="hud-btn-tactical">⬆ UPLOAD_IMAGE {'//'}</button>
          <button
            type="button"
            disabled={busy}
            onClick={handleReset}
            style={{
              border: '1px solid var(--s-border)',
              background: 'transparent',
              color: 'var(--s-text-md)',
              fontSize: '11px',
              fontWeight: 700,
              padding: '8px 16px',
              letterSpacing: '0.08em',
              cursor: busy ? 'not-allowed' : 'pointer',
              transition: 'all 0.12s'
            }} className="hud-btn-tactical">↺ RESET {'//'}</button>
        </div>

        <SpecRow label="GLOBAL_BG" value={<span style={{ color: config.url ? 'var(--s-accent)' : 'var(--s-text-lo)' }}>{config.url ? 'ACTIVE' : 'NONE'}</span>} />
        <SpecRow label="PARALLAX">
          <HUDToggle value={config.parallax} onChange={(v) => onChange({ ...config, parallax: v })} />
        </SpecRow>
      </div>
    </section>
  );
};
