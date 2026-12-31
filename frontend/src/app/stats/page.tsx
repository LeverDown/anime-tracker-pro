"use client";
import React, { useContext, JSX, useMemo } from 'react';
import { motion } from 'framer-motion';
import { BarChart3, TrendingUp, Clock, Star, Activity, PieChart, Layers } from 'lucide-react';
import { AuthContext } from '../AuthContext';
import { useUserStats, useUserCollection } from '@/hooks/queries/useUser';
import { useMounted } from '@/hooks/useIsomorphicLayoutEffect';
import { Button } from '../../components/UI';
import styles from './stats.module.css';

/**
 * StatsPage Protocol — v3.0 (Neural Analytics)
 * Adds: per-card accent borders, thick genre bars with %, score histogram, status breakdown.
 * All colors are semantic-safe (won't clash with ThemeManager).
 */

// Status semantic colors — same as STATUS_MAP throughout the app
const STATUS_COLORS: Record<string, string> = {
  'Watching':      'var(--primary-color)',
  'Completed':     'var(--accent-cyan)',
  'On Hold':       '#fbbf24',
  'Dropped':       '#ef4444',
  'Plan to Watch': 'var(--text-dark)',
};

const STATUS_ORDER = ['Watching', 'Completed', 'Plan to Watch', 'On Hold', 'Dropped'];

export default function StatsPage(): JSX.Element {
  const auth = useContext(AuthContext);
  const user = auth?.user;
  const authLoading = auth?.loading ?? true;
  const mounted = useMounted();

  const { data: stats, isPending: loading } = useUserStats(user);
  const { data: collectionData } = useUserCollection(user);
  const collection = useMemo(() => collectionData || [], [collectionData]);

  /* ── Derived: genre bars ──────────────────────────────────────────── */
  const genreData = useMemo((): [string, number][] => {
    if (!stats?.genre_counts) return [];
    return (Object.entries(stats.genre_counts) as [string, number][])
      .sort(([, a], [, b]) => b - a)
      .slice(0, 10);
  }, [stats]);

  const maxGenreCount = genreData[0]?.[1] as number ?? 1;

  /* ── Derived: status breakdown from collection ────────────────────── */
  const statusBreakdown = useMemo(() => {
    const total = collection.length || 1;
    return STATUS_ORDER.map(status => ({
      status,
      count: collection.filter(i => i.status === status).length,
      pct: Math.round((collection.filter(i => i.status === status).length / total) * 100),
      color: STATUS_COLORS[status],
    })).filter(s => s.count > 0);
  }, [collection]);

  /* ── Derived: score distribution histogram (1-10) ────────────────── */
  const scoreDistribution = useMemo(() => {
    const buckets = Array.from({ length: 10 }, (_, i) => ({
      score: i + 1,
      count: collection.filter(item => item.score !== null && Math.round(item.score ?? 0) === i + 1).length,
    }));
    const maxCount = Math.max(...buckets.map(b => b.count), 1);
    return buckets.map(b => ({ ...b, pct: (b.count / maxCount) * 100 }));
  }, [collection]);

  /* ── Report generator ─────────────────────────────────────────────── */
  const handleGenerateReport = () => {
    if (!stats) return;
    const report = `
// ANIHUB_NEURAL_ANALYTICS_REPORT
// GENERATED: ${new Date().toLocaleString()}
// USER: ${user}

--------------------------------------------------
[METRIC_SUMMARY]
> TITLES_SYNCED:     ${stats.total_anime}
> EPISODES_WATCHED:  ${stats.total_episodes}
> MEAN_SCORE:        ${stats.mean_score?.toFixed(2) || '0.00'}
> TIME_INVESTED:     ${Math.floor((stats.total_episodes || 0) * 23 / 60)}h (≈ ${(((stats.total_episodes || 0) * 23 / 60) / 24).toFixed(1)} days)

[STATUS_BREAKDOWN]
${statusBreakdown.map(s => `> ${s.status.padEnd(18)} | ${s.count} titles (${s.pct}%)`).join('\n')}

[SCORE_DISTRIBUTION]
${scoreDistribution.map(b => `> SCORE ${b.score}  | ${'█'.repeat(Math.round(b.pct / 10))} ${b.count}`).join('\n')}

[GENRE_DNA_DISTRIBUTION]
${genreData.map(([genre, count]) => `> ${genre.padEnd(20)} | ${count} TITLES (${((count / (stats?.total_anime || 1)) * 100).toFixed(1)}%)`).join('\n')}

--------------------------------------------------
// END_OF_TRANSMISSION
    `.trim();

    const blob = new Blob([report], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `neural_report_${user}_${Date.now()}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const hoursWatched = Math.floor((stats?.total_episodes || 0) * 23 / 60);
  const daysWatched  = ((stats?.total_episodes || 0) * 23 / 60 / 24).toFixed(1);

  if (!mounted || authLoading) return <div className={styles.skeletonCard} />;
  if (!user)    return <div className={styles.emptyState}><p className={styles.emptyText}>PLEASE INITIALIZE SESSION TO VIEW ANALYTICS.</p></div>;

  return (
    <div className={`${styles.container} rds-hatch`}>

      {/* ── Header ─────────────────────────────────────────────────── */}
      <header className={styles.header}>
        <div className={styles.headerTop}>
          <h1 className={styles.title}>
            <span className={styles.titlePrefix}>{"//"}</span> NEURAL_ANALYTICS
          </h1>
          <div className={styles.headerMeta}>
            <span><Activity size={13} color="var(--primary-color)" /> SYS // METRICS_ACTIVE</span>
            <div className={styles.headerSep} />
            <span><Activity size={13} /> SECTOR // COGNITIVE_ANALYSIS</span>
          </div>
        </div>

        <div className={styles.reportBar}>
          <span className={styles.reportLabel}>INTEL_REPORT // READY</span>
          <div style={{ flex: 1 }} />
          <Button
            variant="primary"
            icon={<Star size={14} />}
            onClick={handleGenerateReport}
            style={{ borderRadius: 0, fontSize: '10px', fontWeight: 900, fontFamily: 'var(--font-mono)', letterSpacing: '2px' }}
          >
            GENERATE_REPORT //
          </Button>
        </div>
      </header>

      {loading ? (
        <div className={styles.metricsGrid}>
          {Array.from({ length: 4 }).map((_, i) => <div key={i} className={styles.skeletonCard} />)}
        </div>
      ) : (
        <>
          {/* ── Metric cards ─────────────────────────────────────── */}
          <div className={styles.metricsGrid}>

            {/* TITLES_SYNCED — primary color accent */}
            <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.1 }}
              className={styles.metricCard} style={{ borderLeftColor: 'var(--primary-color)' }}>
              <div className={styles.metricHeader}>
                <BarChart3 size={14} color="var(--primary-color)" />
                <span className={styles.metricLabel}>TITLES_SYNCED</span>
              </div>
              <h2 className={styles.metricValue}>{stats?.total_anime || 0}</h2>
              <div className={styles.metricSub}>
                <div className={styles.metricSubBar}>
                  <motion.div
                    className={styles.metricSubBarFill}
                    style={{ background: 'var(--primary-color)' }}
                    initial={{ width: 0 }}
                    animate={{ width: `${Math.min(100, ((stats?.total_anime || 0) / 500) * 100)}%` }}
                    transition={{ duration: 1.2, ease: 'easeOut', delay: 0.2 }}
                  />
                </div>
                <span className={styles.metricSubText} style={{ color: 'var(--primary-color)' }}>
                  {collection.filter(i => i.status === 'Watching').length} ACTIVE
                </span>
              </div>
            </motion.div>

            {/* EPISODES_WATCHED — accent-cyan */}
            <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 }}
              className={styles.metricCard} style={{ borderLeftColor: 'var(--accent-cyan)' }}>
              <div className={styles.metricHeader}>
                <Clock size={14} color="var(--accent-cyan)" />
                <span className={styles.metricLabel}>EPISODES_WATCHED</span>
              </div>
              <h2 className={styles.metricValue}>{stats?.total_episodes || 0}</h2>
              <div className={styles.metricSub}>
                <span className={styles.metricSubText} style={{ color: 'var(--accent-cyan)' }}>
                  ~{Math.round(((stats?.total_episodes || 0) / Math.max(stats?.total_anime || 1, 1)))} EP / TITLE
                </span>
              </div>
            </motion.div>

            {/* MEAN_SCORE — warning amber (semantic) */}
            <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.3 }}
              className={styles.metricCard} style={{ borderLeftColor: '#fbbf24' }}>
              <div className={styles.metricHeader}>
                <TrendingUp size={14} color="#fbbf24" />
                <span className={styles.metricLabel}>MEAN_SCORE</span>
              </div>
              <h2 className={styles.metricValue}>{stats?.mean_score?.toFixed(2) || '0.00'}</h2>
              <div className={styles.metricSub}>
                {/* mini 5-pip score indicator */}
                <div className={styles.scorePips}>
                  {[2, 4, 6, 8, 10].map(threshold => (
                    <div
                      key={threshold}
                      className={styles.scorePip}
                      style={{ background: (stats?.mean_score || 0) >= threshold ? '#fbbf24' : 'var(--hud-footer-border)' }}
                    />
                  ))}
                </div>
                <span className={styles.metricSubText} style={{ color: '#fbbf24' }}>
                  OUT OF 10
                </span>
              </div>
            </motion.div>

            {/* TIME_INVESTED — success green (semantic) */}
            <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.4 }}
              className={styles.metricCard} style={{ borderLeftColor: 'var(--success)' }}>
              <div className={styles.metricHeader}>
                <Activity size={14} color="var(--success)" />
                <span className={styles.metricLabel}>TIME_INVESTED</span>
              </div>
              <h2 className={styles.metricValue}>{hoursWatched}h</h2>
              <div className={styles.metricSub}>
                <span className={styles.metricSubText} style={{ color: 'var(--success)' }}>
                  ≈ {daysWatched} DAYS
                </span>
              </div>
            </motion.div>
          </div>

          {/* ── Main body: two-column layout ─────────────────────── */}
          <div className={styles.bodyGrid}>

            {/* LEFT: Genre distribution */}
            <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.5 }}>
              <div className={styles.panel}>
                <h3 className={styles.panelTitle}>
                  <PieChart size={14} color="var(--primary-color)" />
                  GENRE_DISTRIBUTION_ANALYSIS //
                </h3>

                {genreData.length === 0 ? (
                  <div className={styles.emptyState}>NO_GENRE_DATA_SYNCED</div>
                ) : (
                  <div className={styles.genreList}>
                    {genreData.map(([genre, count], idx) => {
                      const pct = Math.round((count / maxGenreCount) * 100);
                      const displayPct = ((count / (stats?.total_anime || 1)) * 100).toFixed(0);
                      return (
                        <motion.div
                          key={genre}
                          className={styles.genreRow}
                          initial={{ opacity: 0, x: -6 }}
                          animate={{ opacity: 1, x: 0 }}
                          transition={{ delay: 0.5 + idx * 0.04 }}
                        >
                          <span className={styles.genreName}>{genre}</span>
                          <div className={styles.barTrack}>
                            <motion.div
                              className={styles.barFill}
                              initial={{ width: 0 }}
                              animate={{ width: `${pct}%` }}
                              transition={{ duration: 1, ease: 'easeOut', delay: 0.6 + idx * 0.05 }}
                            />
                          </div>
                          <span className={styles.genreCount}>
                            {count} <span style={{ color: 'var(--text-dark)' }}>· {displayPct}%</span>
                          </span>
                        </motion.div>
                      );
                    })}
                  </div>
                )}
              </div>
            </motion.div>

            {/* RIGHT: Status breakdown + Score distribution */}
            <div className={styles.rightCol}>

              {/* Status breakdown */}
              <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.6 }}>
                <div className={styles.panel}>
                  <h3 className={styles.panelTitle}>
                    <Layers size={14} color="var(--primary-color)" />
                    STATUS_BREAKDOWN //
                  </h3>

                  {statusBreakdown.length === 0 ? (
                    <div className={styles.emptyState}>NO_STATUS_DATA</div>
                  ) : (
                    <>
                      {/* Segmented bar */}
                      <div className={styles.statusBar}>
                        {statusBreakdown.map(s => (
                          <motion.div
                            key={s.status}
                            title={`${s.status}: ${s.count} (${s.pct}%)`}
                            className={styles.statusBarSegment}
                            initial={{ scaleX: 0 }}
                            animate={{ scaleX: 1 }}
                            transition={{ duration: 0.8, ease: 'easeOut', delay: 0.7 }}
                            style={{ background: s.color, width: `${s.pct}%`, originX: 0 }}
                          />
                        ))}
                      </div>

                      {/* Legend */}
                      <div className={styles.statusLegend}>
                        {statusBreakdown.map(s => (
                          <div key={s.status} className={styles.statusLegendItem}>
                            <div className={styles.statusDot} style={{ background: s.color }} />
                            <span className={styles.statusLegendLabel}>{s.status.toUpperCase()}</span>
                            <span className={styles.statusLegendCount} style={{ color: s.color }}>{s.count}</span>
                            <span className={styles.statusLegendPct}>{s.pct}%</span>
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              </motion.div>

              {/* Score distribution */}
              <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.7 }}>
                <div className={styles.panel}>
                  <h3 className={styles.panelTitle}>
                    <Star size={14} color="var(--primary-color)" />
                    SCORE_DISTRIBUTION //
                  </h3>

                  <div className={styles.histogram}>
                    {scoreDistribution.map((bucket, i) => (
                      <div key={bucket.score} className={styles.histogramCol}>
                        <span className={styles.histogramCount}>{bucket.count > 0 ? bucket.count : ''}</span>
                        <div className={styles.histogramBarTrack}>
                          <motion.div
                            className={styles.histogramBar}
                            initial={{ height: 0 }}
                            animate={{ height: `${bucket.pct}%` }}
                            transition={{ duration: 0.8, ease: 'easeOut', delay: 0.8 + i * 0.04 }}
                            style={{
                              background: bucket.pct > 70
                                ? 'var(--primary-color)'
                                : bucket.pct > 40
                                  ? `color-mix(in srgb, var(--primary-color) 70%, transparent)`
                                  : `color-mix(in srgb, var(--primary-color) 35%, transparent)`,
                              boxShadow: bucket.pct > 60 ? `0 0 10px var(--primary-glow)` : 'none',
                            }}
                          />
                        </div>
                        <span className={styles.histogramLabel}>{bucket.score}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </motion.div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
