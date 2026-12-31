"use client";
import React from 'react';
import { useRouter } from 'next/navigation';
import axios from 'axios';
import api from '@/api/client';
import { useQueryClient } from '@tanstack/react-query';
import { userKeys } from '@/hooks/queries/useUser';

interface ActionRowProps {
  icon: string;
  label: string;
  desc: string;
  badge?: string;
  danger?: boolean;
  onClick?: () => void;
}

const ActionRow: React.FC<ActionRowProps> = ({ icon, label, desc, badge, danger, onClick }) => (
  <button
    type="button"
    onClick={onClick}
    style={{
      width: '100%',
      textAlign: 'left',
      fontFamily: 'inherit',
      border: danger ? '1px solid rgba(255,45,85,0.4)' : '1px solid var(--s-border)',
      padding: '9px 12px',
      marginBottom: '6px',
      cursor: 'pointer',
      transition: 'all 0.12s',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'space-between',
      background: 'transparent'
    }} className={danger ? 'danger-row-hover' : 'action-row-hover'}>
    <span style={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
      <span aria-hidden="true" style={{ fontSize: '13px', color: danger ? 'var(--s-accent)' : 'var(--s-text-md)' }}>{icon}</span>
      <span>
        <span style={{ display: 'block', fontSize: '12px', fontWeight: 600, letterSpacing: '0.06em', color: danger ? 'var(--s-accent)' : 'var(--s-text-hi)' }}>{label} {'//'}</span>
        <span style={{ display: 'block', fontSize: '10px', color: 'var(--s-text-md)', marginTop: '2px' }}>{desc}</span>
      </span>
    </span>
    <span style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
      {badge && (
        <span style={{
          fontSize: '8px',
          padding: '1px 5px',
          border: '1px solid var(--s-cyan-dim)',
          color: 'var(--s-cyan)'
        }}>{badge}</span>
      )}
      <span aria-hidden="true" style={{ fontSize: '10px', color: danger ? 'var(--s-accent)' : 'var(--s-text-lo)' }}>→</span>
    </span>
  </button>
);

export const SecurityProtocol: React.FC<{ username: string; onSync?: () => Promise<void> | void; onLogout?: () => Promise<void> | void }> = ({ username, onSync, onLogout }) => {
  const [status, setStatus] = React.useState('AUTH // SECURE');
  const [syncing, setSyncing] = React.useState(false);
  const [importError, setImportError] = React.useState<string | null>(null);
  const [showPasswordForm, setShowPasswordForm] = React.useState(false);
  const [currentPassword, setCurrentPassword] = React.useState('');
  const [newPassword, setNewPassword] = React.useState('');
  const [confirmPassword, setConfirmPassword] = React.useState('');
  const [passwordError, setPasswordError] = React.useState<string | null>(null);
  const [passwordSaving, setPasswordSaving] = React.useState(false);
  const queryClient = useQueryClient();
  const router = useRouter();
  const fileInputRef = React.useRef<HTMLInputElement>(null);

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !username) {
      e.target.value = '';
      return;
    }

    setImportError(null);
    try {
      setStatus('SYSTEM // IMPORT_IN_PROGRESS');
      const formData = new FormData();
      formData.append('file', file);

      const endpoint = file.name.toLowerCase().endsWith('.xml') ? '/import/mal' : '/import/animeschedule';
      const res = await api.post(`${endpoint}?username=${encodeURIComponent(username)}`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      });

      const inserted = res.data?.inserted ?? 0;
      const updated = res.data?.updated ?? 0;
      setStatus(`SYSTEM // IMPORT_SUCCESS (+${inserted} new, ${updated} updated)`);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: userKeys.all() }),
        queryClient.invalidateQueries({ queryKey: ['backlog'] }),
      ]);
    } catch (err) {
      console.error("IMPORT_FAILED", err);
      const detail = axios.isAxiosError(err) ? err.response?.data?.detail : undefined;
      const message = typeof detail === 'string' && detail ? detail : 'DATA_IMPORT_FAILED';
      setStatus('SYSTEM // IMPORT_FAILURE');
      setImportError(message);
    } finally {
      e.target.value = '';
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handlePurge = async () => {
    if (!confirm('INITIATE_PURGE_PROTOCOL? THIS ACTION IS IRREVERSIBLE AND WILL WIPE ALL YOUR LISTS.')) return;
    
    try {
      setStatus('SYSTEM // PURGE_IN_PROGRESS');
      await api.delete('/collection/purge', { params: { username } });
      
      // Force-reset all TanStack Query caches and clear everything
      await queryClient.resetQueries({ queryKey: ['user'] });
      queryClient.clear();
      
      setStatus('SYSTEM // PURGE_COMPLETE');
      setTimeout(() => {
        // Full page reload to ensure zero cached state in memory or storage
        window.location.href = '/';
      }, 1500);
    } catch (err) {
      console.error("PURGE_FAILED", err);
      setStatus('SYSTEM // PURGE_FAILURE');
      alert("CRITICAL_ERROR: PURGE_PROTOCOL_FAILED");
    }
  };

  const handleExport = async (format: 'json' | 'csv' = 'json') => {
    if (!username) return;
    try {
      setStatus('SYSTEM // EXPORT_IN_PROGRESS...');
      const res = await api.get(`/collection/export?username=${encodeURIComponent(username)}`);
      const data = res.data as Record<string, unknown>[];

      let blob: Blob;
      let filename: string;

      if (format === 'csv') {
        // Build CSV from the JSON array
        if (!data || data.length === 0) {
          setStatus('SYSTEM // EXPORT_EMPTY: NO_DATA');
          alert('No data to export.');
          return;
        }
        const headers = Object.keys(data[0]);
        const csvRows = [
          headers.join(','),
          ...data.map(row =>
            headers.map(h => {
              const val = row[h];
              const str = val === null || val === undefined ? '' : String(val);
              // Escape fields that contain commas or quotes
              return str.includes(',') || str.includes('"') || str.includes('\n')
                ? `"${str.replace(/"/g, '""')}"`
                : str;
            }).join(',')
          )
        ];
        blob = new Blob([csvRows.join('\n')], { type: 'text/csv;charset=utf-8;' });
        filename = `anihub_archive_${username}.csv`;
      } else {
        const payload = {
          exported_by: username,
          exported_at: new Date().toISOString(),
          version: '2.4.1',
          total: data.length,
          collection: data,
        };
        blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
        filename = `anihub_archive_${username}.json`;
      }

      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);

      setStatus(`SYSTEM // EXPORT_COMPLETE (${data.length} entries → ${format.toUpperCase()})`);
    } catch (err) {
      console.error('EXPORT_FAILED', err);
      setStatus('SYSTEM // EXPORT_FAILURE');
      alert('CRITICAL_ERROR: DATA_EXPORT_FAILED');
    }
  };

  const handleExportPrompt = () => {
    // Let user choose format via a simple confirm dialog
    // true → CSV, false → JSON
    const wantCsv = window.confirm(
      'EXPORT_ARCHIVE FORMAT SELECTION\n\n' +
      'Click OK for CSV (spreadsheet-compatible)\n' +
      'Click Cancel for JSON (full fidelity, re-importable)'
    );
    handleExport(wantCsv ? 'csv' : 'json');
  };

  const handleSync = async () => {
    if (!username || syncing) return;
    setSyncing(true);
    setStatus('CACHE // SYNC_IN_PROGRESS...');
    try {
      await queryClient.invalidateQueries({ queryKey: ['user'] });
      await queryClient.refetchQueries({ queryKey: ['user'], type: 'active' });
      await onSync?.();
      setStatus('CACHE // LOCAL_CACHE_REFRESHED');
    } catch (err) {
      console.error('SYNC_FAILED', err);
      setStatus('CACHE // SYNC_FAILED');
    } finally {
      setSyncing(false);
    }
  };

  const handlePasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setPasswordError(null);
    if (!currentPassword) {
      setPasswordError('Enter your current password.');
      return;
    }
    if (newPassword.length < 8) {
      setPasswordError('New password must be at least 8 characters long.');
      return;
    }
    if (new TextEncoder().encode(newPassword).length > 72) {
      setPasswordError('New password must be at most 72 bytes in UTF-8.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError('New passwords do not match.');
      return;
    }
    setPasswordSaving(true);
    setStatus('AUTH // UPDATING_CREDENTIALS...');
    try {
      await api.post('/auth/change-password', {
        current_password: currentPassword,
        new_password: newPassword,
      });
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      setShowPasswordForm(false);
      setStatus('AUTH // PASSWORD_UPDATED');
    } catch (err) {
      const detail = axios.isAxiosError(err) ? err.response?.data?.detail : undefined;
      setPasswordError(typeof detail === 'string' ? detail : 'Failed to update password.');
      setStatus('AUTH // PASSWORD_UPDATE_FAILED');
    } finally {
      setPasswordSaving(false);
    }
  };

  const handleTerminate = async () => {
    if (!confirm('!!! CRITICAL_ALERT !!!\n\nYOU ARE ABOUT TO PERMANENTLY TERMINATE THIS IDENTITY.\nTHIS WILL DELETE ALL COLLECTIONS, HISTORY, AND YOUR USER ACCOUNT.\n\nTHIS ACTION CANNOT BE UNDONE. PROCEED?')) return;
    
    try {
      setStatus('SYSTEM // IDENTITY_DELETION_SEQUENCE_ACTIVE');
      await api.delete('/user/account', { params: { username } });
      
      setStatus('SYSTEM // IDENTITY_TERMINATED');
      if (onLogout) {
        await onLogout();
      } else {
        await queryClient.cancelQueries();
        queryClient.clear();
        router.replace('/');
      }
    } catch (err) {
      console.error("TERMINATION_FAILED", err);
      setStatus('SYSTEM // TERMINATION_FAILURE');
      alert("CRITICAL_ERROR: IDENTITY_TERMINATION_SEQUENCE_FAULT");
    }
  };

  return (
    <section id="security" className="sector">
      <div className="sector-header">
        <div className="sector-title">⊕ SECURITY_PROTOCOL //</div>
        <div className="sector-status">{status}</div>
      </div>
      <div className="sector-body">
        <ActionRow icon="↺" label={syncing ? 'REFRESHING_CACHE' : 'REFRESH_LOCAL_CACHE'} desc="Reload profile, theme, and collection data from server" onClick={handleSync} />
        <ActionRow icon="⬆" label="IMPORT_ARCHIVE" desc="Upload AniList / MAL / AnimeSchedule archive" onClick={() => fileInputRef.current?.click()} />
        <input 
          type="file" 
          ref={fileInputRef} 
          style={{ display: 'none' }} 
          accept=".json,.xml" 
          aria-label="Import archive file"
          onChange={handleImport} 
        />
        {importError && (
          <div role="alert" style={{ fontSize: '10px', color: 'var(--accent-crimson, #ef4444)', marginBottom: '8px', padding: '4px 6px', border: '1px solid rgba(239, 68, 68, 0.35)' }}>
            IMPORT_ERROR // {importError}
          </div>
        )}
        <ActionRow icon="⬇" label="EXPORT_ARCHIVE" desc="Download full data archive — JSON / CSV" onClick={handleExportPrompt} />
        <ActionRow
          icon="⊕"
          label="CHANGE_PASSWORD"
          desc="Update account password"
          onClick={() => {
            setPasswordError(null);
            setShowPasswordForm((prev) => !prev);
          }}
        />
        {showPasswordForm && (
          <form
            onSubmit={handlePasswordSubmit}
            style={{
              border: '1px solid var(--s-border)',
              background: 'var(--s-bg)',
              padding: '10px 12px',
              marginBottom: '8px',
              display: 'flex',
              flexDirection: 'column',
              gap: '8px',
            }}
          >
            <input
              type="password"
              aria-label="Current password"
              placeholder="Current password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              style={{ padding: '6px 8px', fontSize: '11px' }}
              autoComplete="current-password"
            />
            <input
              type="password"
              aria-label="New password"
              placeholder="New password (min 8 chars)"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              style={{ padding: '6px 8px', fontSize: '11px' }}
              autoComplete="new-password"
            />
            <input
              type="password"
              aria-label="Confirm new password"
              placeholder="Confirm new password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              style={{ padding: '6px 8px', fontSize: '11px' }}
              autoComplete="new-password"
            />
            {passwordError && (
              <div style={{ fontSize: '10px', color: 'var(--accent-crimson, #ef4444)' }}>
                {passwordError}
              </div>
            )}
            <div style={{ display: 'flex', gap: '8px', justifyContent: 'flex-end' }}>
              <button
                type="button"
                onClick={() => {
                  setShowPasswordForm(false);
                  setPasswordError(null);
                }}
                style={{
                  background: 'transparent',
                  border: '1px solid var(--s-border)',
                  color: 'var(--s-text-md)',
                  padding: '5px 10px',
                  fontSize: '10px',
                  cursor: 'pointer',
                }}
              >
                CANCEL
              </button>
              <button
                type="submit"
                disabled={passwordSaving}
                style={{
                  background: 'var(--s-accent)',
                  border: 'none',
                  color: 'var(--s-text-hi)',
                  padding: '5px 12px',
                  fontSize: '10px',
                  fontWeight: 700,
                  cursor: passwordSaving ? 'not-allowed' : 'pointer',
                }}
              >
                {passwordSaving ? 'SAVING...' : 'UPDATE_PASSWORD'}
              </button>
            </div>
          </form>
        )}

        <div id="danger-zone" style={{
          marginTop: '12px',
          border: '1px solid var(--s-danger-border)',
          background: 'var(--s-danger-bg)',
          padding: '14px 16px'
        }}>
          <div style={{ fontSize: '11px', fontWeight: 700, color: 'var(--s-accent)', letterSpacing: '0.12em', marginBottom: '10px' }}>
            ⚠ DANGER_ZONE // IRREVERSIBLE OPERATIONS
          </div>
          <ActionRow icon="⊘" label="PURGE_ALL_DATA" desc="Wipe all lists and preferences" danger onClick={handlePurge} />
          <ActionRow icon="💀" label="TERMINATE_IDENTITY" desc="Delete account and all neural data" danger onClick={handleTerminate} />
          <ActionRow
            icon="→"
            label="TERMINATE_SESSION"
            desc="Sign out of this browser session"
            danger
            onClick={() => {
              if (confirm('TERMINATE_CURRENT_SESSION?')) {
                void onLogout?.();
              }
            }}
          />
        </div>
      </div>

      <style>{`
        .action-row-hover:hover,
        .action-row-hover:focus-visible {
          border-color: var(--s-border-h) !important;
          background: var(--s-accent-dim) !important;
        }
        .danger-row-hover:hover,
        .danger-row-hover:focus-visible {
          background: rgba(255, 0, 40, 0.15) !important;
          border-color: var(--s-accent) !important;
        }
      `}</style>
    </section>
  );
};
