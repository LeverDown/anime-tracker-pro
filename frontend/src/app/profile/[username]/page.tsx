"use client";
import { useState, useEffect, useContext } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { motion } from 'framer-motion';
import axios from 'axios';
import api, { BACKEND_URL } from '../../../api/client';
import { UserProfile } from '../../../api/user';
import { AuthContext } from '../../AuthContext';
import styles from './profile.module.css';
import { Button } from '../../../components/UI';
import {
  Activity, Star, Share2, CheckCircle,
  PlayCircle, Clock, Layers, Settings, BarChart3,
} from 'lucide-react';

/* ── Taste archetype maps ─────────────────────────────────────────── */
const tasteMap: Record<string, string> = {
  'Action':       'SHOUNEN_JUNKIE',
  'Romance':      'ROMANCE_CONNOISSEUR',
  'Comedy':       'GAG_MASTER',
  'Fantasy':      'ISEKAI_PROTAGONIST',
  'Sci-Fi':       'FUTURIST',
  'Drama':        'TEARJERKER_COLLECTOR',
  'Slice of Life':'COZY_WATCHER',
  'Horror':       'THRILL_SEEKER',
  'Psychological':'MINDGAME_ADDICT',
  'Adventure':    'WORLD_EXPLORER',
  'Supernatural': 'OCCULT_OPERATOR',
  'Mystery':      'CASE_CLOSED_ENJOYER',
};

const tasteDesc: Record<string, string> = {
  'SHOUNEN_JUNKIE':       'HIGH OCTANE · POWER SCALING · NEVER DROPS',
  'ROMANCE_CONNOISSEUR':  'SLOW BURNS · HAND HOLDING · EMOTIONAL WRECK',
  'GAG_MASTER':           'CTRL+ALT+GIGGLE · NO SERIOUS ANIME ALLOWED',
  'ISEKAI_PROTAGONIST':   'OVERPOWERED · ANOTHER WORLD · TRUCK-KUNNNN',
  'FUTURIST':             'HARD SF · MECH SUITS · EXISTENTIAL DREAD',
  'TEARJERKER_COLLECTOR': 'FEELS HUNTER · TISSUES REQUIRED · CERTIFIED CRIER',
  'COZY_WATCHER':         'SLICE OF LIFE · WARM BEVERAGES · NO CONFLICT',
  'THRILL_SEEKER':        'GORE ENJOYER · SLEEPS WITH LIGHTS ON · BRAVE',
  'MINDGAME_ADDICT':      'GALAXY BRAIN · CHESS NOT CHECKERS · TRUST ISSUES',
  'WORLD_EXPLORER':       'LORE DEEP DIVER · MAP COLLECTOR · SIDEQUESTS',
  'OCCULT_OPERATOR':      'DEMONS · EXORCISMS · EVERYTHING IS A SPIRIT',
  'CASE_CLOSED_ENJOYER':  'DETECTIVE VISION · SPOILERS ALREADY KNOWN',
};

/* ── Stat card definitions ────────────────────────────────────────── */
const STAT_DEFS = [
  { key: 'total_titles',   label: 'TITLES',    icon: <Layers size={14} />,      accent: 'var(--primary-color)' },
  { key: 'completed',      label: 'COMPLETED', icon: <CheckCircle size={14} />, accent: 'var(--success)'       },
  { key: 'total_episodes', label: 'EPISODES',  icon: <PlayCircle size={14} />,  accent: 'var(--accent-cyan)'   },
  { key: 'avg_score',      label: 'AVG_SCORE', icon: <Star size={14} />,        accent: '#fbbf24'              },
  { key: 'days_watched',   label: 'DAYS',      icon: <Clock size={14} />,       accent: '#a78bfa'              },
] as const;

/* ──────────────────────────────────────────────────────────────────── */

export default function PublicProfilePage() {
  const params   = useParams();
  const router   = useRouter();
  const username = params?.username as string;
  const auth     = useContext(AuthContext);
  const viewer   = auth?.user;               // currently logged-in user
  const [profileState, setProfileState] = useState<{
    targetUsername: string;
    profile: UserProfile | null;
    loading: boolean;
    errorKind: 'none' | 'not_found' | 'error';
  }>(() => ({
    targetUsername: username || '',
    profile: null,
    loading: Boolean(username),
    errorKind: 'none',
  }));
  const [retryToken, setRetryToken] = useState(0);
  const [toast,   setToast]   = useState('');
  const [cacheBuster] = useState<number>(() => Date.now());
  const isCurrentTarget = profileState.targetUsername === (username || '');
  const profile = isCurrentTarget ? profileState.profile : null;
  const loading = isCurrentTarget ? profileState.loading : Boolean(username);
  const errorKind = isCurrentTarget ? profileState.errorKind : 'none';
  const isOwnProfile = Boolean(
    viewer && (profile?.username || username) && viewer.toLowerCase() === (profile?.username || username).toLowerCase()
  );

  const getFullUrl = (path: string) => {
    if (!path) return '';
    const base = path.startsWith('/uploads') ? `${BACKEND_URL}${path}` : path;
    return `${base}?t=${cacheBuster}`;
  };

  const showToast = (msg: string) => { setToast(msg); setTimeout(() => setToast(''), 3000); };

  useEffect(() => {
    if (!username) return;
    let active = true;
    api.get(`/profile/${encodeURIComponent(username)}`)
      .then(r => {
        if (!active) return;
        setProfileState({
          targetUsername: username,
          profile: r.data,
          loading: false,
          errorKind: 'none',
        });
      })
      .catch((err) => {
        if (!active) return;
        const status = axios.isAxiosError(err) ? err.response?.status : undefined;
        setProfileState({
          targetUsername: username,
          profile: null,
          loading: false,
          errorKind: status === 404 ? 'not_found' : 'error',
        });
      });
    return () => { active = false; };
  }, [username, retryToken]);

  if (loading) return <div className={styles.container}><div className={styles.skeletonHero} /><div className={styles.skeletonStats} /></div>;
  if (errorKind === 'error') return (
    <div className={styles.container} style={{ textAlign: 'center', padding: '100px', display: 'flex', flexDirection: 'column', gap: '16px', alignItems: 'center' }}>
      <p className={styles.levelLabel}>PROFILE_UPLINK_FAILED // UNABLE TO LOAD PROFILE.</p>
      <Button
        variant="secondary"
        onClick={() => {
          setProfileState({ targetUsername: username || '', profile: null, loading: true, errorKind: 'none' });
          setRetryToken((t) => t + 1);
        }}
      >
        RETRY //
      </Button>
    </div>
  );
  if (!profile || errorKind === 'not_found') return (
    <div className={styles.container} style={{ textAlign: 'center', padding: '100px' }}>
      <p className={styles.levelLabel}>USER_NOT_FOUND // ERROR_404</p>
    </div>
  );

  const topGenre      = profile.top_genres?.[0]?.name ?? '';
  const tasteProfile  = tasteMap[topGenre] ?? `${topGenre?.toUpperCase() || 'UNKNOWN'}_ENTHUSIAST`;
  const tasteTagline  = tasteDesc[tasteProfile] ?? 'UNDEFINED · GENRE_AGNOSTIC · CHAOTIC NEUTRAL';
  const maxGenre      = profile.top_genres?.[0]?.count ?? 1;

  const statValues: Record<string, string | number> = {
    total_titles:   profile.total_titles   ?? 0,
    completed:      profile.completed      ?? 0,
    total_episodes: profile.total_episodes ?? 0,
    avg_score:      profile.avg_score != null ? profile.avg_score.toFixed(1) : '—',
    days_watched:   profile.days_watched   ?? 0,
  };

  return (
    <div className={`${styles.container} rds-hatch`}>
      {toast && <div className={styles.toast}>{toast} {'//'}</div>}

      {/* ── Page header bar ────────────────────────────────────────── */}
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <h1 className={styles.title}>
            <span className={styles.titlePrefix}>{"//"}</span> NEURAL_IDENTITY
          </h1>
          <div className={styles.headerMeta}>
            <span>
              <Activity size={13} color="var(--primary-color)" /> SYS //{' '}
              {profile.is_public === false ? 'PRIVATE_PROFILE' : 'PUBLIC_PROFILE'}
            </span>
            <div className={styles.headerSep} />
            <span>SECTOR // USER_CORE</span>
          </div>
        </div>
      </header>

      {/* ── Hero banner ────────────────────────────────────────────── */}
      <div
        className={styles.hero}
        style={{
          background: profile.banner_url
            ? `url(${getFullUrl(profile.banner_url)}) center/cover no-repeat`
            : 'linear-gradient(135deg, var(--bg-deep) 0%, var(--hud-topbar-bg) 100%)',
        }}
      >
        {/* Scanline overlay on banner */}
        <div className={styles.heroScanline} />
        <div className={styles.heroOverlay}>
          {/* Avatar */}
          <motion.div
            className={styles.avatarWrapper}
            initial={{ opacity: 0, scale: 0.9 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.4 }}
          >
            {profile.pfp_url ? (
              <img src={getFullUrl(profile.pfp_url)} alt={profile.username} className={styles.avatarImage} />
            ) : (
              <div className={styles.avatarPlaceholder}>{profile.username[0].toUpperCase()}</div>
            )}
          </motion.div>

          {/* Identity */}
          <motion.div
            className={styles.identityInfo}
            initial={{ opacity: 0, x: -12 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ duration: 0.4, delay: 0.1 }}
          >
            <h2 className={styles.username}>{profile.username}</h2>
            <div className={styles.metaRow}>
              <span className={styles.tasteBadge}>{tasteProfile}</span>
              <span className={styles.levelLabel}>LVL // {Math.floor(profile.total_titles / 5) + 1} OTAKU_NODE</span>
            </div>
          </motion.div>

          {/* Actions */}
          <motion.div
            className={styles.actionGroup}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.2 }}
          >
            {isOwnProfile && (
              <Button
                variant="tactical"
                onClick={() => router.push('/settings')}
                icon={<Settings size={14} />}
                style={{ borderRadius: 0, fontSize: '10px', fontWeight: 900, fontFamily: 'var(--font-mono)' }}
              >
                EDIT_PROFILE
              </Button>
            )}
            <Button
              variant="tactical"
              onClick={() => { navigator.clipboard.writeText(window.location.href); showToast('Link copied!'); }}
              icon={<Share2 size={14} />}
              style={{ borderRadius: 0, fontSize: '10px', fontWeight: 900, fontFamily: 'var(--font-mono)' }}
            >
              SHARE_IDENTITY
            </Button>
          </motion.div>
        </div>
      </div>

      {/* ── Stat cards ─────────────────────────────────────────────── */}
      <div className={styles.statsGrid}>
        {STAT_DEFS.map(({ key, label, icon, accent }, i) => (
          <motion.div
            key={key}
            className={styles.statCard}
            style={{ borderTopColor: accent }}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.1 + i * 0.06 }}
          >
            <div className={styles.statHeader} style={{ color: accent }}>
              {icon}
              <span className={styles.statLabel}>{label}</span>
            </div>
            <div className={styles.statValue}>{statValues[key]}</div>
          </motion.div>
        ))}
      </div>

      {/* ── Body: 60/40 two-column ─────────────────────────────────── */}
      <div className={styles.bodyGrid}>

        {/* LEFT — Genre DNA */}
        {profile.top_genres?.length > 0 && (
          <motion.div
            className={styles.panel}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.35 }}
          >
            <h2 className={styles.panelTitle}>
              <BarChart3 size={13} color="var(--primary-color)" />
              TOP_GENRE_DNA //
            </h2>
            <div className={styles.genreList}>
              {profile.top_genres.map((g, i) => {
                const pct = Math.round((g.count / maxGenre) * 100);
                return (
                  <motion.div
                    key={g.name}
                    className={styles.genreRow}
                    initial={{ opacity: 0, x: -6 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: 0.4 + i * 0.04 }}
                  >
                    <span className={styles.genreName}>{g.name?.toUpperCase()}</span>
                    <div className={styles.genreBarTrack}>
                      <motion.div
                        className={styles.genreBarFill}
                        initial={{ width: 0 }}
                        animate={{ width: `${pct}%` }}
                        transition={{ duration: 0.9, ease: 'easeOut', delay: 0.45 + i * 0.05 }}
                      />
                    </div>
                    <span className={styles.genreCount}>×{g.count}</span>
                  </motion.div>
                );
              })}
            </div>
          </motion.div>
        )}

        {/* RIGHT — Taste profile + quick stats */}
        <div className={styles.rightCol}>

          {/* Taste Profile panel */}
          <motion.div
            className={styles.panel}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.4 }}
          >
            <h2 className={styles.panelTitle}>
              <Star size={13} color="var(--primary-color)" />
              TASTE_PROFILE //
            </h2>
            <div className={styles.tasteBox}>
              <div className={styles.tasteCornerTL} />
              <div className={styles.tasteCornerBR} />
              <div className={styles.tasteArchetype}>{tasteProfile}</div>
              <div className={styles.tasteTagline}>{tasteTagline}</div>
            </div>
          </motion.div>

          {/* Level / completion quick info */}
          <motion.div
            className={styles.panel}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.5 }}
          >
            <h2 className={styles.panelTitle}>
              <Activity size={13} color="var(--primary-color)" />
              COMPLETION_METRICS //
            </h2>
            <div className={styles.metricsRows}>
              {[
                { label: 'COMPLETION RATE', val: profile.total_titles ? `${Math.round((profile.completed / profile.total_titles) * 100)}%` : '—', accent: 'var(--success)' },
                { label: 'CURRENTLY WATCHING', val: profile.watching ?? '—', accent: 'var(--primary-color)' },
                { label: 'ON HOLD', val: profile.on_hold ?? '—', accent: '#fbbf24' },
                { label: 'DROPPED', val: profile.dropped ?? '—', accent: '#ef4444' },
              ].map(row => (
                <div key={row.label} className={styles.metricsRow}>
                  <span className={styles.metricsLabel}>{row.label}</span>
                  <span className={styles.metricsVal} style={{ color: row.accent }}>{row.val}</span>
                </div>
              ))}
            </div>
          </motion.div>
        </div>
      </div>

      {/* ── Completed Archive ──────────────────────────────────────── */}
      {profile.completed_shows?.length > 0 && (
        <motion.div
          className={styles.archiveSection}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.55 }}
        >
          <div className={styles.archiveHeader}>
            <h2 className={styles.panelTitle} style={{ margin: 0, borderBottom: 'none', paddingBottom: 0 }}>
              <Star size={13} color="var(--primary-color)" />
              COMPLETED_ARCHIVE // ({profile.completed})
            </h2>
          </div>
          <div className={styles.showsGrid}>
            {profile.completed_shows.map((show) => (
              <div
                key={show.anime_id}
                className={styles.showThumb}
                onClick={() => window.location.assign(`/anime/${show.anime_id}`)}
              >
                {show.image_url ? (
                  <img src={show.image_url} alt={show.title} className={styles.showImage} />
                ) : (
                  <div className={styles.avatarPlaceholder} style={{ fontSize: '10px' }}>{show.title}</div>
                )}
                {/* Hover overlay */}
                <div className={styles.showOverlay}>
                  <span className={styles.showOverlayTitle}>{show.title}</span>
                  {show.score > 0 && (
                    <span className={styles.showOverlayScore}>★ {show.score}</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </motion.div>
      )}
    </div>
  );
}
