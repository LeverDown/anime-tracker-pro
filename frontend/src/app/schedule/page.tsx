"use client";
import React, { useState, JSX, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { BroadcastSlider, DataPacket } from '../../components/UI';
import { useSchedule } from '@/lib/scheduleApi';
import { AiringEntry } from '@/types/schedule';

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

/** Returns today's name (Mon-based) */
function getTodayName(): string {
  const jsDay = new Date().getDay(); // 0=Sun
  return DAYS[jsDay === 0 ? 6 : jsDay - 1];
}

/** Live clock component — ticks every second */
const LiveClock: React.FC<{ timezone: string }> = ({ timezone }) => {
  const [time, setTime] = useState<string>('');

  useEffect(() => {
    const update = () => {
      try {
        setTime(new Date().toLocaleTimeString('en-US', {
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
          timeZone: timezone,
          hour12: false,
        }));
      } catch {
        setTime(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }));
      }
    };
    update();
    const t = setInterval(update, 1000);
    return () => clearInterval(t);
  }, [timezone]);

  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontFamily: 'var(--font-mono)', fontSize: '12px', color: 'var(--spec-val-color)', fontWeight: 900 }}>
      <motion.span
        animate={{ opacity: [1, 0.3, 1] }}
        transition={{ duration: 1, repeat: Infinity, ease: 'linear' }}
        style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--primary-color)', display: 'inline-block' }}
      />
      {time}
    </div>
  );
};

export default function SchedulePage(): JSX.Element {
  const [mounted, setMounted] = useState<boolean>(false);
  const [todayName, setTodayName] = useState<string>(() => getTodayName());
  const [activeDay, setActiveDay] = useState<string>(() => getTodayName());
  const [direction, setDirection] = useState<1 | -1>(1);
  const [timezone, setTimezone] = useState<string>('UTC');
  const [now] = useState<number>(() => Math.floor(Date.now() / 1000));

  useEffect(() => {
    setMounted(true);
    try {
      const userTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (userTz) setTimezone(userTz);
    } catch {}
    const localToday = getTodayName();
    setTodayName(localToday);
  }, []);

  const { data: response, isPending, isError, error } = useSchedule(activeDay, timezone);
  const airing = response?.data || [];

  const handleDayChange = (newDay: string) => {
    const oldIdx = DAYS.indexOf(activeDay);
    const newIdx = DAYS.indexOf(newDay);
    setDirection(newIdx > oldIdx ? 1 : -1);
    setActiveDay(newDay);
  };

  const mapToDataPacket = (item: AiringEntry): Record<string, unknown> => {
    const date       = new Date(item.airing_at * 1000);
    const timeString = item.airing_at ? date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
    let tzAbbr = '';
    try {
      const parts = new Intl.DateTimeFormat('en-US', { timeZoneName: 'short' }).formatToParts(date);
      const tzPart = parts.find(p => p.type === 'timeZoneName');
      if (tzPart) tzAbbr = tzPart.value;
    } catch {
      tzAbbr = 'UTC';
    }

    // Urgency: show "X MINS" chip if airing within the hour
    const diff = item.airing_at - now;
    let airtimeOverride: string;
    if (!item.airing_at) {
      airtimeOverride = 'TIME TBD';
    } else if (diff > 0 && diff <= 3600) {
      const mins = Math.floor(diff / 60);
      airtimeOverride = mins <= 0 ? `EP ${item.episode} // AIRING NOW` : `EP ${item.episode} // ${mins}m`;
    } else {
      airtimeOverride = `EP ${item.episode} @ ${timeString} ${tzAbbr}`;
    }

    return {
      id:    item.id_mal || item.id,
      title: {
        romaji:  item.title_romaji,
        english: item.title_english || item.title_romaji
      },
      coverImage: {
        large:      item.cover_image,
        extraLarge: item.cover_image
      },
      averageScore: item.average_score || null,
      episodes:     item.episodes || item.episode,
      episode:      item.episode,
      status:       item.status || 'RELEASING',
      format:       item.format || 'TV',
      genres:       item.genres || [],
      description:  item.description || '',
      season:       'CURRENT',
      seasonYear:   new Date().getFullYear(),
      airtimeOverride,
      nextAiringEpisode: null,
      // Pass diff for potential urgency colouring in DataPacket
      _airingDiff: diff,
    };
  };

  // Try-zone abbreviation for display
  let tzDisplay = timezone;
  try {
    const parts = new Intl.DateTimeFormat('en-US', { timeZoneName: 'short', timeZone: timezone }).formatToParts(new Date());
    const tzPart = parts.find(p => p.type === 'timeZoneName');
    if (tzPart) tzDisplay = tzPart.value;
  } catch {}

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100vh', background: 'var(--bg-deep)' }}>
      {/* ── Tactical Uplink Header ─────────────────────────────────────── */}
      <header style={{ 
        padding: '10px 20px', 
        borderBottom: '1px solid var(--glow-border)',
        display: 'flex', 
        justifyContent: 'space-between', 
        alignItems: 'center',
        background: 'rgba(5, 5, 8, 0.4)',
        backdropFilter: 'blur(10px)',
        zIndex: 10,
        gap: '12px',
      }}>
        <div 
          suppressHydrationWarning
          style={{ fontSize: '11px', letterSpacing: '0.1em', color: 'var(--spec-title-color)', fontFamily: 'var(--font-mono)', fontWeight: 900 }}
        >
          ANIHUB // BROADCAST INTEL // {mounted ? tzDisplay.toUpperCase() : 'UTC'}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '16px' }}>
          {/* Live clock */}
          {timezone && <LiveClock timezone={timezone} />}

          {/* System status */}
          <div style={{ fontSize: '11px', color: 'var(--spec-val-color)', display: 'flex', alignItems: 'center', fontFamily: 'var(--font-mono)', fontWeight: 900, gap: '4px' }}>
            SYS: <span style={{ color: isError ? 'var(--spec-error-color, #ff2d55)' : 'var(--spec-val-color)', fontWeight: 900 }}>
              {isError ? 'ERROR' : (response?.meta?.source === 'jikan' ? 'DEGRADED' : 'NOMINAL')}
            </span>
            <motion.div
              animate={{ opacity: [1, 1, 0, 0, 1] }}
              transition={{ duration: 1.5, repeat: Infinity, times: [0, 0.45, 0.5, 0.95, 1], ease: 'linear' }}
              style={{ 
                width: '7px', 
                height: '7px', 
                borderRadius: '50%', 
                background: isError ? 'var(--spec-error-color, #ff2d55)' : 'var(--primary-color)',
                boxShadow: isError ? '0 0 8px var(--spec-error-color, #ff2d55)' : '0 0 8px var(--primary-color)',
              }}
            />
          </div>
        </div>
      </header>

      {/* ── Day Slider ─────────────────────────────────────────────────── */}
      {activeDay && (
        <BroadcastSlider 
          activeDay={activeDay} 
          onDayChange={handleDayChange}
          direction={direction}
          todayName={todayName}
        />
      )}

      {/* ── Grid ───────────────────────────────────────────────────────── */}
      <main style={{ flex: 1, position: 'relative', overflowY: 'auto' }} className="rds-scroll">
        <AnimatePresence mode="wait">
          {!activeDay || isPending ? (
            <motion.div
              key="loading"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))',
                gap: '1px',
                background: 'var(--glow-grid-gap)',
                minHeight: '100%'
              }}
            >
              {Array.from({ length: 12 }).map((_, idx) => (
                <div key={idx} style={{
                  background: 'rgba(255,255,255,0.02)',
                  height: '360px',
                  animation: 'pulse 1.5s infinite ease-in-out'
                }} />
              ))}
            </motion.div>
          ) : isError ? (
            <motion.div
              key="error"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              style={{ textAlign: 'center', padding: '100px', color: 'var(--spec-error-color, #ff2d55)', fontFamily: 'var(--font-mono)', fontSize: '12px' }}
            >
              UPLINK_FAILURE // {error?.message || 'UNABLE TO RETRIEVE SCHEDULE DATA'}
            </motion.div>
          ) : airing.length === 0 ? (
            <motion.div
              key="empty"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              style={{ textAlign: 'center', padding: '100px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)', fontSize: '12px' }}
            >
              NO_TRANSMISSIONS_LOCATED_FOR_THIS_SECTOR
            </motion.div>
          ) : (
            <motion.div
              key={activeDay}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))',
                gap: '1px',
                background: 'var(--glow-grid-gap)',
                minHeight: '100%'
              }}
            >
              {airing.map((item, idx) => (
                <DataPacket 
                  key={item.id_mal || item.id}
                  {...mapToDataPacket(item)}
                  index={idx}
                />
              ))}
            </motion.div>
          )}
        </AnimatePresence>
      </main>
    </div>
  );
}
