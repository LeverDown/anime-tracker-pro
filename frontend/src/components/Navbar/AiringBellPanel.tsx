"use client";

import React, { useEffect, useState, useContext } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Clock, Calendar, ExternalLink, ChevronRight, X } from 'lucide-react';
import Link from 'next/link';
import { AuthContext } from '@/app/AuthContext';
import { IntelContext } from '@/context/IntelContext';
import api from '@/api/client';

// ── Types ─────────────────────────────────────────────────────────────────────

interface ScheduleEntry {
  id: number;
  id_mal?: number;
  title_romaji: string;
  title_english?: string;
  cover_image: string;
  airing_at: number;
  episode: number;
}

interface PanelEpisode {
  id: number;
  title: string;
  episode: number;
  airingAt: number;
  thumbnail: string;
  source: 'sse' | 'schedule';
}

type UrgencyBucket = 'NOW' | 'HOUR' | 'TODAY' | 'TOMORROW';

// ── Helpers ───────────────────────────────────────────────────────────────────

function getUrgency(airingAt: number, now: number): UrgencyBucket {
  const diff = airingAt - now;
  if (diff <= 0 && diff > -3600) return 'NOW';
  if (diff > 0 && diff <= 3600)  return 'HOUR';
  const endOfDay = new Date();
  endOfDay.setHours(23, 59, 59, 999);
  if (airingAt <= endOfDay.getTime() / 1000) return 'TODAY';
  return 'TOMORROW';
}

function formatCountdown(airingAt: number, now: number): string {
  const diff = airingAt - now;
  if (diff <= 0) return 'AIRING NOW';
  if (diff < 3600) {
    const m = Math.floor(diff / 60);
    const s = diff % 60;
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }
  const h = Math.floor(diff / 3600);
  const m = Math.floor((diff % 3600) / 60);
  return `${h}h ${m}m`;
}

function formatAirTime(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

// ── Countdown Cell ────────────────────────────────────────────────────────────

const CountdownCell: React.FC<{ airingAt: number }> = ({ airingAt }) => {
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));

  useEffect(() => {
    const t = setInterval(() => setNow(Math.floor(Date.now() / 1000)), 1000);
    return () => clearInterval(t);
  }, []);

  const urgency  = getUrgency(airingAt, now);
  const label    = formatCountdown(airingAt, now);
  const isLive   = urgency === 'NOW';
  const isSoon   = urgency === 'HOUR';

  return (
    <div style={{
      fontFamily: 'var(--font-mono)',
      fontSize: '11px',
      fontWeight: 900,
      color: isLive ? '#ef4444' : isSoon ? 'var(--primary-color)' : 'var(--text-dim)',
      display: 'flex',
      alignItems: 'center',
      gap: '4px',
      minWidth: '64px',
      justifyContent: 'flex-end',
      letterSpacing: '0.05em',
    }}>
      {isLive && (
        <motion.span
          animate={{ opacity: [1, 0, 1] }}
          transition={{ duration: 0.8, repeat: Infinity }}
          style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', background: '#ef4444', flexShrink: 0 }}
        />
      )}
      {label}
    </div>
  );
};

// ── Episode Row ───────────────────────────────────────────────────────────────

const EpisodeRow: React.FC<{ ep: PanelEpisode }> = ({ ep }) => {
  const [imgError, setImgError] = useState(false);
  const [now] = useState(() => Math.floor(Date.now() / 1000));
  const urgency = getUrgency(ep.airingAt, now);
  const isLive  = urgency === 'NOW';

  return (
    <motion.div
      initial={{ opacity: 0, x: 12 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: 12 }}
      transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '10px',
        padding: '8px 14px',
        borderBottom: '1px solid var(--hud-footer-border)',
        background: isLive ? 'hsla(0, 84%, 60%, 0.06)' : 'transparent',
        borderLeft: isLive ? '2px solid #ef4444' : '2px solid transparent',
        transition: 'background 0.2s',
        cursor: 'default',
      }}
    >
      {/* Thumbnail */}
      <div style={{
        width: 36,
        height: 48,
        flexShrink: 0,
        background: 'var(--hud-thumb-bg)',
        position: 'relative',
        overflow: 'hidden',
      }}>
        {!imgError && ep.thumbnail && (
          <img
            src={ep.thumbnail}
            alt=""
            onError={() => setImgError(true)}
            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
          />
        )}
        {imgError && (
          <div style={{
            width: '100%', height: '100%',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            fontSize: '8px', color: 'var(--text-dark)', fontFamily: 'var(--font-mono)',
          }}>
            NSG
          </div>
        )}
      </div>

      {/* Info */}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{
          fontSize: '11px',
          fontWeight: 900,
          color: 'var(--text-main)',
          fontFamily: 'var(--font-mono)',
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          textTransform: 'uppercase',
          letterSpacing: '0.04em',
        }}>
          {ep.title}
        </div>
        <div style={{
          fontSize: '10px',
          color: 'var(--text-dark)',
          fontFamily: 'var(--font-mono)',
          marginTop: '2px',
          display: 'flex',
          alignItems: 'center',
          gap: '6px',
        }}>
          <span style={{ color: 'var(--spec-key-color)' }}>EP {ep.episode}</span>
          <span>·</span>
          <span>{formatAirTime(ep.airingAt)}</span>
        </div>
      </div>

      {/* Countdown */}
      <CountdownCell airingAt={ep.airingAt} />
    </motion.div>
  );
};

// ── Section Header ────────────────────────────────────────────────────────────

const BucketHeader: React.FC<{ label: string; color: string; count: number }> = ({ label, color, count }) => (
  <div style={{
    padding: '6px 14px 4px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    background: 'var(--bg-deep)',
    borderBottom: `1px solid ${color}30`,
  }}>
    <span style={{
      fontSize: '9px',
      fontWeight: 900,
      color,
      fontFamily: 'var(--font-mono)',
      letterSpacing: '0.2em',
      textTransform: 'uppercase',
    }}>
      ● {label}
    </span>
    <span style={{
      fontSize: '9px',
      color: 'var(--text-dark)',
      fontFamily: 'var(--font-mono)',
    }}>
      {count}
    </span>
  </div>
);

// ── Main Panel ────────────────────────────────────────────────────────────────

interface AiringBellPanelProps {
  onClose: () => void;
}

export const AiringBellPanel: React.FC<AiringBellPanelProps> = ({ onClose }) => {
  const intel   = useContext(IntelContext);
  const auth    = useContext(AuthContext);
  const user    = auth?.user;

  const [scheduleEps, setScheduleEps] = useState<PanelEpisode[]>([]);
  const [loading,     setLoading]     = useState(() => !!user);
  const [now,         setNow]         = useState(() => Math.floor(Date.now() / 1000));

  useEffect(() => {
    const t = setInterval(() => setNow(Math.floor(Date.now() / 1000)), 60000);
    return () => clearInterval(t);
  }, []);

  // sseStatus: 'live' if we have upcoming SSE episodes
  const sseIsLive = (intel?.upcomingEpisodes?.length ?? 0) > 0;

  // Fetch today's schedule on open and cross-reference with watchlist
  useEffect(() => {
    if (!user) return;

    const tz  = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone; } catch { return 'UTC'; } })();
    const day = ['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'][new Date().getDay()];

    (async () => {
      try {
        const [scheduleResult, collectionResult] = await Promise.allSettled([
          api.get(`/anime/schedule?day=${day}&timezone=${encodeURIComponent(tz)}`),
          api.get(`/collection?username=${user}`),
        ]);

        const scheduleEntries: ScheduleEntry[] = 
          scheduleResult.status === 'fulfilled' ? scheduleResult.value.data?.data || [] : [];
        const collection: { anime_id?: number; idMal?: number }[] = 
          collectionResult.status === 'fulfilled' ? collectionResult.value.data?.data || [] : [];

        if (scheduleResult.status === 'rejected') {
          console.warn('[AiringBellPanel] Failed to fetch schedule:', scheduleResult.reason);
        }
        if (collectionResult.status === 'rejected') {
          console.warn('[AiringBellPanel] Failed to fetch collection:', collectionResult.reason);
        }

        // Build a set of tracked IDs (both anilist and mal)
        const trackedIds = new Set<number>();
        collection.forEach(item => {
          if (item.anime_id) trackedIds.add(item.anime_id);
          if (item.idMal)    trackedIds.add(item.idMal);
        });

        // Filter schedule to only tracked shows, then convert to PanelEpisode
        const fetchNow = Math.floor(Date.now() / 1000);
        const tracked = scheduleEntries
          .filter(e => trackedIds.has(e.id) || (e.id_mal && trackedIds.has(e.id_mal)))
          .filter(e => e.airing_at - fetchNow > -3600) // exclude episodes that aired >1h ago
          .map<PanelEpisode>(e => ({
            id:        e.id,
            title:     e.title_english || e.title_romaji,
            episode:   e.episode,
            airingAt:  e.airing_at,
            thumbnail: e.cover_image,
            source:    'schedule',
          }));

        setScheduleEps(tracked);
      } catch (err) {
        console.warn('[AiringBellPanel] Failed to process schedule', err);
      } finally {
        setLoading(false);
      }
    })();
  }, [user]);

  // Merge SSE episodes on top of schedule episodes (SSE is source-of-truth for imminent alerts)
  const mergedEps: PanelEpisode[] = (() => {
    const sseEps = (intel?.upcomingEpisodes || []).map<PanelEpisode>(ep => ({
      id:        ep.id,
      title:     ep.title,
      episode:   ep.episode,
      airingAt:  ep.airingAt,
      thumbnail: ep.thumbnail,
      source:    'sse',
    }));

    // Deduplicate: SSE entries take priority over schedule entries for same show+ep
    const map = new Map<string, PanelEpisode>();
    scheduleEps.forEach(ep => map.set(`${ep.id}_${ep.episode}`, ep));
    sseEps.forEach(ep => map.set(`${ep.id}_${ep.episode}`, ep)); // SSE wins
    return Array.from(map.values()).sort((a, b) => a.airingAt - b.airingAt);
  })();

  // Bucket episodes
  const buckets: Record<UrgencyBucket, PanelEpisode[]> = { NOW: [], HOUR: [], TODAY: [], TOMORROW: [] };
  mergedEps.forEach(ep => buckets[getUrgency(ep.airingAt, now)].push(ep));

  const bucketConfig: { key: UrgencyBucket; label: string; color: string }[] = [
    { key: 'NOW',      label: 'AIRING NOW',      color: '#ef4444' },
    { key: 'HOUR',     label: 'NEXT 60 MINUTES', color: 'var(--primary-color)' },
    { key: 'TODAY',    label: 'LATER TODAY',      color: 'var(--text-dim)' },
    { key: 'TOMORROW', label: 'TOMORROW',         color: 'var(--text-dark)' },
  ];

  const hasAny = mergedEps.length > 0;

  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.95, y: -8 }}
      animate={{ opacity: 1, scale: 1,    y: 0  }}
      exit={{   opacity: 0, scale: 0.95, y: -8  }}
      transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
      style={{
        position: 'absolute',
        top: 'calc(100% + 6px)',
        right: 0,
        width: 360,
        background: 'var(--hud-topbar-bg)',
        border: '1px solid var(--hud-footer-border)',
        boxShadow: '0 24px 60px rgba(0,0,0,0.85)',
        zIndex: 1200,
        overflow: 'hidden',
        maxHeight: '80vh',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      {/* ── Panel Header ─────────────────────────────────────────────── */}
      <div style={{
        padding: '10px 14px',
        borderBottom: '1px solid var(--hud-footer-border)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        background: 'var(--bg-deep)',
        flexShrink: 0,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Clock size={12} color="var(--primary-color)" />
          <span style={{
            fontSize: '10px',
            fontWeight: 900,
            color: 'var(--spec-title-color)',
            fontFamily: 'var(--font-mono)',
            letterSpacing: '0.18em',
            textTransform: 'uppercase',
          }}>
            AIRING INTEL
          </span>
          {/* Live SSE indicator — only shows when we've received a recent SSE event */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
            <motion.span
              animate={sseIsLive ? { opacity: [1, 0.3, 1] } : { opacity: 0.3 }}
              transition={sseIsLive ? { duration: 2, repeat: Infinity } : {}}
              style={{ width: 5, height: 5, borderRadius: '50%', background: sseIsLive ? 'var(--primary-color)' : 'var(--text-dark)', display: 'inline-block' }}
            />
            <span style={{ fontSize: '8px', color: sseIsLive ? 'var(--spec-val-color)' : 'var(--text-dark)', fontFamily: 'var(--font-mono)', letterSpacing: '0.1em' }}>
              {sseIsLive ? 'LIVE' : 'IDLE'}
            </span>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          {/* CLEAR — resets the unread badge */}
          {(intel?.upcomingEpisodes?.length ?? 0) > 0 && (
            <button
              onClick={() => intel?.clearUnread()}
              title="Mark all as read"
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '4px',
                padding: '3px 8px',
                background: 'transparent',
                border: '1px solid var(--hud-footer-border)',
                color: 'var(--text-dark)',
                fontFamily: 'var(--font-mono)',
                fontSize: '8px',
                fontWeight: 900,
                letterSpacing: '0.1em',
                cursor: 'pointer',
                textTransform: 'uppercase',
                transition: 'all 150ms',
              }}
              onMouseEnter={e => { (e.currentTarget as HTMLButtonElement).style.borderColor = 'var(--primary-color)'; (e.currentTarget as HTMLButtonElement).style.color = 'var(--primary-color)'; }}
              onMouseLeave={e => { (e.currentTarget as HTMLButtonElement).style.borderColor = 'var(--hud-footer-border)'; (e.currentTarget as HTMLButtonElement).style.color = 'var(--text-dark)'; }}
            >
              <X size={8} /> CLEAR
            </button>
          )}

          <Link
            href="/schedule"
            onClick={onClose}
            style={{
              fontSize: '9px',
              fontWeight: 900,
              color: 'var(--primary-color)',
              fontFamily: 'var(--font-mono)',
              letterSpacing: '0.1em',
              textDecoration: 'none',
              display: 'flex',
              alignItems: 'center',
              gap: '3px',
              textTransform: 'uppercase',
              border: '1px solid var(--glow-border)',
              padding: '3px 8px',
            }}
          >
            FULL SCHEDULE <ChevronRight size={10} />
          </Link>
        </div>
      </div>

      {/* ── Body ─────────────────────────────────────────────────────── */}
      <div style={{ overflowY: 'auto', flex: 1 }} className="rds-scroll">
        {loading ? (
          // Skeleton rows
          Array.from({ length: 3 }).map((_, i) => (
            <div key={i} style={{
              display: 'flex', alignItems: 'center', gap: '10px',
              padding: '8px 14px', borderBottom: '1px solid var(--hud-footer-border)',
            }}>
              <div style={{ width: 36, height: 48, background: 'var(--hud-thumb-bg)', animation: 'pulse 1.5s infinite' }} />
              <div style={{ flex: 1 }}>
                <div style={{ height: 11, background: 'var(--hud-thumb-bg)', marginBottom: 6, width: '70%', animation: 'pulse 1.5s infinite' }} />
                <div style={{ height: 9,  background: 'var(--hud-thumb-bg)', width: '40%', animation: 'pulse 1.5s infinite' }} />
              </div>
            </div>
          ))
        ) : !hasAny ? (
          <div style={{
            padding: '48px 24px',
            textAlign: 'center',
            color: 'var(--text-dark)',
            fontFamily: 'var(--font-mono)',
            fontSize: '10px',
            letterSpacing: '0.1em',
          }}>
            <Calendar size={28} color="var(--hud-footer-border)" style={{ marginBottom: 12, display: 'block', margin: '0 auto 12px' }} />
            NO TRACKED SHOWS AIRING TODAY
            <div style={{ marginTop: '8px', fontSize: '9px', color: 'var(--hud-footer-left)' }}>
              ADD SHOWS TO YOUR WATCHLIST TO TRACK THEM
            </div>
          </div>
        ) : (
          <AnimatePresence mode="popLayout">
            {bucketConfig.map(({ key, label, color }) => {
              const eps = buckets[key];
              if (eps.length === 0) return null;
              return (
                <React.Fragment key={key}>
                  <BucketHeader label={label} color={color} count={eps.length} />
                  {eps.map(ep => (
                    <EpisodeRow key={`${ep.id}_${ep.episode}`} ep={ep} />
                  ))}
                </React.Fragment>
              );
            })}
          </AnimatePresence>
        )}
      </div>

      {/* ── Footer ───────────────────────────────────────────────────── */}
      {hasAny && (
        <div style={{
          padding: '6px 14px',
          borderTop: '1px solid var(--hud-footer-border)',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexShrink: 0,
          background: 'var(--bg-deep)',
        }}>
          <span style={{ fontSize: '9px', color: 'var(--hud-footer-left)', fontFamily: 'var(--font-mono)', letterSpacing: '0.08em' }}>
            {mergedEps.length} TRANSMISSIONS TRACKED
          </span>
          <Link href="/schedule" onClick={onClose} style={{
            fontSize: '9px',
            color: 'var(--primary-color)',
            fontFamily: 'var(--font-mono)',
            textDecoration: 'none',
            display: 'flex',
            alignItems: 'center',
            gap: '3px',
            letterSpacing: '0.08em',
          }}>
            VIEW ALL <ExternalLink size={9} />
          </Link>
        </div>
      )}

      {/* Tactical scanline overlay */}
      <div style={{
        position: 'absolute', inset: 0, pointerEvents: 'none', zIndex: 5,
        background: 'repeating-linear-gradient(0deg, transparent, transparent 1px, hsla(var(--primary-hsl), 0.025) 1px, hsla(var(--primary-hsl), 0.025) 2px)',
      }} />
    </motion.div>
  );
};
