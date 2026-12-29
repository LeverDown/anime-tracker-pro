"use client";
import React, { useState, useEffect, useContext, JSX, useMemo } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Activity } from 'lucide-react';
import { 
  PlayCircle, CheckCircle, Clock, 
  XCircle, Search, ChevronRight,
  TrendingUp, BarChart3, Filter,
  Layers, ChevronUp, ChevronDown, 
  Dices, Trash2, RefreshCw, Upload, X,
  LayoutGrid, List, ArrowUpDown
} from 'lucide-react';


import { AuthContext } from '../AuthContext';
import { useRouter } from 'next/navigation';
import { useUserCollection, useUpdateProgress, useUpdateScore, useDeleteFromCollection, userKeys } from '@/hooks/queries/useUser';
import { useQueryClient } from '@tanstack/react-query';
import api from '@/lib/axios';
import { Button, MediaCard, Card } from '../../components/UI';
import styles from './collection.module.css';

/* eslint-disable @next/next/no-img-element */

interface CollectionItem {
  anime_id: number;
  title: string;
  image_url: string;
  status: string;
  score: number | null;
  episodes: number | null;
  progress: number;
  genres: string;
  series_name?: string;
  seasons_json?: string;
  season_year?: number | null;
}

const STATUS_MAP = [
  { id: 'Watching', label: 'WATCHING', icon: <PlayCircle size={16} />, color: 'var(--primary-color)' },
  { id: 'Completed', label: 'COMPLETED', icon: <CheckCircle size={16} />, color: 'var(--accent-cyan)' },
  { id: 'On Hold', label: 'ON HOLD', icon: <Clock size={16} />, color: '#fbbf24' },
  { id: 'Dropped', label: 'DROPPED', icon: <XCircle size={16} />, color: '#ef4444' },
  { id: 'Plan to Watch', label: 'PLAN TO WATCH', icon: <Clock size={16} />, color: 'var(--text-dim)' },
];


/**
 * CollectionPage Protocol — v5.1 (Polymorphic MediaCard)
 * Standardizes the archive sector with the platform-wide MediaCard architecture.
 */
export default function CollectionPage(): JSX.Element {
  const auth = useContext(AuthContext);
  const user = auth?.user;
  const router = useRouter();
  
  const [mounted, setMounted] = useState<boolean>(false);
  const [activeTab, setActiveTab] = useState<string>('Watching');
  const [search, setSearch] = useState<string>('');
  const { data: collectionData, isPending: loading } = useUserCollection(user);
  const collection = collectionData || [];
  const queryClient = useQueryClient();
  const [expandedStack, setExpandedStack] = useState<string | null>(null);
  const [showFilters, setShowFilters] = useState<boolean>(false);
  const [genreFilter, setGenreFilter] = useState<string>('ALL');
  const [localProgress, setLocalProgress] = useState<Record<number, number>>({});
  const [importing, setImporting] = useState<boolean>(false);
  const fileInputRef = React.useRef<HTMLInputElement>(null);
  const [viewMode, setViewMode] = useState<'GRID' | 'LIST'>('GRID');
  const [sortMode, setSortMode] = useState<'TITLE' | 'SCORE' | 'PROGRESS' | 'ADDED'>('ADDED');
  const [showSort, setShowSort] = useState<boolean>(false);

  useEffect(() => {
    /* eslint-disable-next-line react-hooks/set-state-in-effect */
    setMounted(true);
  }, []);

  const { mutate: updateProgress } = useUpdateProgress();
  const { mutate: updateScore } = useUpdateScore();
  const { mutate: deleteAnime } = useDeleteFromCollection();

  const handleScoreUpdate = (animeId: number, newScore: number) => {
    if (!user) return;
    updateScore({
      username: user,
      anime_id: animeId,
      score: newScore
    });
  };

  const handleProgressUpdate = (animeId: number, newProgress: number) => {
    if (!user) return;
    const item = collection.find(i => i.anime_id === animeId);
    if (!item) return;

    updateProgress({
      username: user,
      anime_id: animeId,
      episode_progress: newProgress,
      seasons_json: item.seasons_json
    });
  };
  
  const handleDelete = (animeId: number) => {
    if (!user) return;
    if (!window.confirm("PROTOCOL_WARNING // ARE YOU SURE YOU WANT TO PURGE THIS INTEL FROM THE ARCHIVE?")) return;

    deleteAnime({ username: user, animeId }, {
      onSuccess: () => {
        if (expandedStack) {
          const remainingInStack = collection.filter(i => i.anime_id !== animeId && i.series_name === expandedStack);
          if (remainingInStack.length <= 1) setExpandedStack(null);
        }
      }
    });
  };

  const handleSync = async () => {
    if (!user) return;
    setImporting(true);
    try {
      const res = await api.post(`/sync/anilist?username=${user}`);
      alert(res.data.message || "Sync Initiated");
      // Poll or wait? Let's just invalidate for now
      setTimeout(() => {
        queryClient.invalidateQueries({ queryKey: userKeys.all() });
      }, 3000);
    } catch (err) {
      console.error("Sync failed:", err);
      alert("Sync failed. Ensure your username matches your AniList account.");
    } finally {
      setImporting(false);
    }
  };

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !user) return;

    setImporting(true);
    const formData = new FormData();
    formData.append('file', file);

    try {
      const res = await api.post(`/import/mal?username=${user}`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      });
      alert(res.data.message || "Import Successful");
      queryClient.invalidateQueries({ queryKey: userKeys.collection(user, "All") });
    } catch (err) {
      console.error("Import failed:", err);
      alert("Import failed. Ensure file is valid MAL XML.");
    } finally {
      setImporting(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const genres = useMemo(() => {
    const all = collection.flatMap(item => item.genres?.split(',').map(g => g.trim()) || []);
    return ['ALL', ...Array.from(new Set(all)).filter(Boolean).sort()];
  }, [collection]);

  const counts = useMemo(() => {
    return STATUS_MAP.reduce((acc, tab) => {
      acc[tab.id] = collection.filter(item => item.status?.toLowerCase() === tab.id.toLowerCase()).length;
      return acc;
    }, {} as Record<string, number>);
  }, [collection]);

  const grouped = useMemo(() => {
    const filtered = collection
      .filter(item => item.status?.toLowerCase() === activeTab?.toLowerCase())
      .filter(item => item.title.toLowerCase().includes(search.toLowerCase()))
      .filter(item => genreFilter === 'ALL' || (item.genres && item.genres.toLowerCase().includes(genreFilter.toLowerCase())));

    /**
     * GROUPING ENGINE v8 — Graph-Based Series Name
     *
     * series_name is now a canonical, database-derived franchise key populated
     * by core/series_grouper.py via AniList's relation graph. The frontend no
     * longer guesses — it just reads what the backend already resolved.
     *
     * Fallback for items without a series_name: use the raw title as-is,
     * making every unresolved title its own group (no false merges).
     */
    const res = filtered.reduce((acc: Record<string, CollectionItem[]>, item) => {
      const key = (item.series_name && item.series_name.trim())
        ? item.series_name.trim()
        : item.title;

      if (!acc[key]) acc[key] = [];
      acc[key].push(item);
      return acc;
    }, {} as Record<string, CollectionItem[]>);

    /**
     * Sort seasons within each stack ascending by season_year (primary),
     * then by PART/COUR number (tie-breaker for split-cours sharing a year).
     * Items with no season_year sort to the end (announced-but-undated).
     * latest = items[items.length - 1] (the newest season).
     */
    const extractPart = (title: string): number => {
      const m = title.toUpperCase().match(/(?:PART|COUR)\s+(\d+)/);
      return m ? parseInt(m[1]) : 1;
    };

    Object.values(res).forEach(items => {
      items.sort((a, b) => {
        const yearA = a.season_year ?? Infinity;  // undated → sort last
        const yearB = b.season_year ?? Infinity;
        if (yearA !== yearB) return yearA - yearB;
        return extractPart(a.title) - extractPart(b.title);
      });
    });

    return res;
  }, [collection, activeTab, search, genreFilter]);


  /** Sort the grouped entries according to sortMode */
  const sortedGrouped = useMemo(() => {
    const entries = Object.entries(grouped);
    return entries.sort(([keyA, itemsA], [keyB, itemsB]) => {
      switch (sortMode) {
        case 'TITLE':
          return keyA.localeCompare(keyB);
        case 'SCORE': {
          const scoreA = Math.max(...itemsA.map(i => i.score ?? 0));
          const scoreB = Math.max(...itemsB.map(i => i.score ?? 0));
          return scoreB - scoreA;
        }
        case 'PROGRESS': {
          const pctA = itemsA.reduce((s, i) => s + (i.progress || 0), 0) / Math.max(itemsA.reduce((s, i) => s + (i.episodes || 1), 0), 1);
          const pctB = itemsB.reduce((s, i) => s + (i.progress || 0), 0) / Math.max(itemsB.reduce((s, i) => s + (i.episodes || 1), 0), 1);
          return pctB - pctA;
        }
        case 'ADDED':
        default:
          return 0; // preserve insertion order
      }
    });
  }, [grouped, sortMode]);

  const SORT_OPTIONS: { id: 'TITLE' | 'SCORE' | 'PROGRESS' | 'ADDED'; label: string }[] = [
    { id: 'ADDED',    label: 'RECENTLY ADDED' },
    { id: 'TITLE',    label: 'TITLE A→Z' },
    { id: 'SCORE',    label: 'SCORE ↓' },
    { id: 'PROGRESS', label: 'PROGRESS ↓' },
  ];

  const activeTabIndex = STATUS_MAP.findIndex(t => t.id === activeTab);
  void activeTabIndex;

  if (!mounted) return <div className={styles.skeletonCard} />;
  if (!user) return <div className={styles.emptyState}><p className={styles.emptyText}>PLEASE INITIALIZE SESSION TO VIEW COLLECTION.</p></div>;

  return (
    <div className={`${styles.container} rds-hatch`}>
      <header className={styles.header}>
        <div className={styles.topRow}>
          <h1 className={styles.title}>
            <span className={styles.titlePrefix}>{"//"}</span> MY COLLECTION
          </h1>
          
          <div style={{ fontSize: '10px', color: 'var(--spec-val-color)', display: 'flex', alignItems: 'center', gap: '12px', fontFamily: 'var(--font-mono)' }}>
            <span style={{ opacity: 0.6 }}>ARCHIVE_SYNC_NODES // {collection.length.toString().padStart(3, '0')}</span>
            <div style={{ width: '1px', height: '10px', background: 'var(--hud-footer-border)' }} />
            SYS: <span style={{ color: 'var(--spec-val-color)', marginLeft: '4px', fontWeight: 800 }}>NOMINAL</span>
            <motion.div
              animate={{ opacity: [1, 1, 0, 0, 1] }}
              transition={{ duration: 1.5, repeat: Infinity, times: [0, 0.45, 0.5, 0.95, 1], ease: "linear" }}
              style={{
                marginLeft: '8px',
                width: '8px',
                height: '8px',
                borderRadius: '50%',
                background: 'var(--spec-val-color)',
                boxShadow: '0 0 8px var(--spec-val-color)'
              }}
            />
          </div>
        </div>

        <div className={styles.statusList}>
          {STATUS_MAP.map(tab => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`${styles.statusButton} ${isActive ? styles.statusButtonActive : ''}`}
              >
                <span className={styles.statusButtonIcon}>{tab.icon}</span>
                {tab.label}
                <span className={styles.countBadge}>{counts[tab.id] || 0}</span>
              </button>
            );
          })}
        </div>

        <div className={styles.searchRow}>
          {/* Context count */}
          <div className={styles.searchCountBadge}>
            <span className={styles.searchCountDot} />
            <span>{Object.values(grouped).flat().length}</span>
            <span style={{ color: 'var(--text-dark)', marginLeft: '2px' }}>TITLES</span>
          </div>

          {/* Search input */}
          <div className={styles.searchInputWrapper}>
            <Search size={13} color="var(--text-dark)" style={{ flexShrink: 0 }} />
            <input
              className={styles.searchInput}
              placeholder="SEARCH_NEURAL_ARCHIVE..."
              value={search}
              onChange={e => setSearch(e.target.value)}
            />
            {search ? (
              <button className={styles.searchClear} onClick={() => setSearch('')}>
                <X size={11} />
              </button>
            ) : (
              <span className={styles.searchSlashHint}>/</span>
            )}
          </div>

          <div className={styles.actionGroup}>
            {/* ── GRID / LIST toggle ───────────────────── */}
            <div className={styles.viewToggle}>
              <button
                className={`${styles.viewToggleBtn} ${viewMode === 'GRID' ? styles.viewToggleBtnActive : ''}`}
                onClick={() => setViewMode('GRID')}
                title="Grid View"
              >
                <LayoutGrid size={13} />
                GRID
              </button>
              <button
                className={`${styles.viewToggleBtn} ${viewMode === 'LIST' ? styles.viewToggleBtnActive : ''}`}
                onClick={() => setViewMode('LIST')}
                title="List View"
              >
                <List size={13} />
                LIST
              </button>
            </div>

            {/* ── SORT dropdown ────────────────────────── */}
            <div style={{ position: 'relative', height: '100%', display: 'flex' }}>
              <button
                className={`${styles.sortBtn} ${sortMode !== 'ADDED' ? styles.sortBtnActive : ''}`}
                onClick={() => setShowSort(v => !v)}
              >
                <ArrowUpDown size={12} />
                SORT
                {sortMode !== 'ADDED' && <span className={styles.sortActiveLabel}>{sortMode}</span>}
              </button>
              <AnimatePresence>
                {showSort && (
                  <motion.div
                    initial={{ opacity: 0, y: -6 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -6 }}
                    transition={{ duration: 0.15 }}
                    className={styles.sortDropdown}
                  >
                    {SORT_OPTIONS.map(opt => (
                      <button
                        key={opt.id}
                        className={`${styles.sortOption} ${sortMode === opt.id ? styles.sortOptionActive : ''}`}
                        onClick={() => { setSortMode(opt.id); setShowSort(false); }}
                      >
                        {sortMode === opt.id && <span style={{ color: 'hsl(var(--primary-hsl))', marginRight: '6px' }}>▶</span>}
                        {opt.label}
                      </button>
                    ))}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>

            {activeTab === 'Plan to Watch' && (
              <button className={`${styles.toolbarBtn} ${styles.toolbarBtnPrimary}`} onClick={() => router.push('/backlog')}>
                <Dices size={13} />
                ROULETTE //
              </button>
            )}

            <button className={styles.toolbarBtn} onClick={() => router.push('/stats')}>
              <Activity size={13} />
              STATS
            </button>

            <input 
              type="file" 
              ref={fileInputRef} 
              style={{ display: 'none' }} 
              accept=".xml" 
              onChange={handleImport} 
            />

            {/* SYNC — primary action, glows, spins when active */}
            <button
              className={`${styles.toolbarBtn} ${styles.toolbarBtnPrimary}`}
              onClick={handleSync}
              disabled={importing}
            >
              <motion.div
                animate={importing ? { rotate: 360 } : { rotate: 0 }}
                transition={importing ? { duration: 1, repeat: Infinity, ease: 'linear' } : { duration: 0 }}
                style={{ display: 'flex' }}
              >
                <RefreshCw size={13} />
              </motion.div>
              {importing ? 'SYNCING...' : 'SYNC'}
            </button>

            {/* IMPORT */}
            <button
              className={styles.toolbarBtn}
              onClick={() => fileInputRef.current?.click()}
              disabled={importing}
            >
              <Upload size={13} />
              IMPORT
            </button>

            {/* FILTERS — shows active count badge */}
            <button
              className={`${styles.toolbarBtn} ${showFilters ? styles.toolbarBtnFilterActive : ''}`}
              onClick={() => setShowFilters(!showFilters)}
            >
              <Filter size={13} />
              FILTERS
              {genreFilter !== 'ALL' && (
                <span className={styles.filterActiveBadge}>1</span>
              )}
            </button>
          </div>
        </div>

        <AnimatePresence>
          {showFilters && (
            <motion.div 
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: 'auto', opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              style={{ overflow: 'hidden' }}
            >
              <div style={{ 
                padding: '10px 14px', 
                background: 'var(--packet-bg)', 
                borderTop: '1px solid var(--hud-footer-border)',
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                flexWrap: 'wrap',
              }}>
                <span style={{
                  fontSize: '9px',
                  color: 'var(--chip-category-color)',
                  fontWeight: 900,
                  fontFamily: 'var(--font-mono)',
                  letterSpacing: '0.15em',
                  flexShrink: 0,
                }}>GENRE//</span>
                {genres.map(g => (
                  <button
                    key={g}
                    onClick={() => setGenreFilter(g)}
                    className={`${styles.filterChip} ${genreFilter === g ? styles.filterChipActive : ''}`}
                  >
                    {g}
                  </button>
                ))}
                {genreFilter !== 'ALL' && (
                  <button
                    onClick={() => setGenreFilter('ALL')}
                    className={styles.filterClearAll}
                  >
                    <X size={10} /> CLEAR
                  </button>
                )}
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </header>

      {loading ? (
        <div className={styles.collectionGrid}>
          {Array.from({ length: 12 }).map((_, i) => <div key={i} className={styles.skeletonCard} />)}
        </div>
      ) : Object.keys(grouped).length === 0 ? (
        <div className={styles.emptyState}>
          <p className={styles.emptyText}>NO_INTEL_DETECTED_IN_THIS_SECTOR.</p>
        </div>
      ) : viewMode === 'LIST' ? (
        /* ── LIST VIEW ─────────────────────────────────────────────────── */
        <div className={styles.listView}>
          {sortedGrouped.map(([series, items], idx) => {
            const latest = items[items.length - 1];  // newest season (sorted ascending by season_year)
            const totalProg = items.reduce((sum, item) => sum + (localProgress[item.anime_id] !== undefined ? localProgress[item.anime_id] : (item.progress || 0)), 0);
            const totalEps = items.reduce((sum, item) => sum + (item.episodes || 0), 0);
            // If the newest season is still airing (episodes unknown), progress is indeterminate
            const isIndeterminate = latest.episodes == null;
            const pct = isIndeterminate ? null : Math.min(100, (totalProg / (totalEps || 1)) * 100);
            const scoreColor = latest.score && latest.score >= 8 ? 'var(--accent-cyan)' : latest.score && latest.score >= 6 ? '#fbbf24' : 'var(--text-dim)';
            return (
              <motion.div
                key={series}
                initial={{ opacity: 0, x: -8 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: idx * 0.03 }}
                className={styles.listRow}
                onClick={() => router.push(`/anime/${latest.anime_id}`)}
              >
                {/* Thumbnail */}
                <img src={latest.image_url} alt={series} loading="lazy" decoding="async" className={styles.listThumb} />

                {/* Title + genres */}
                <div className={styles.listMeta}>
                  <span className={styles.listTitle}>{series}</span>
                  {items.length > 1 && (
                    <span className={styles.listSeasons}>{items.length} SEASONS</span>
                  )}
                  <span className={styles.listGenres}>{latest.genres?.split(',').slice(0, 3).join(' · ')}</span>
                </div>

                {/* Progress bar + label */}
                <div className={styles.listProgress}>
                  <div className={styles.listProgressBar}>
                    {pct !== null
                      ? <div className={styles.listProgressFill} style={{ width: `${pct}%`, background: activeTab === 'Completed' ? 'var(--accent-cyan)' : 'var(--primary-color)' }} />
                      : <div className={styles.listProgressFill} style={{ width: '40%', background: 'var(--text-dim)', opacity: 0.4, animation: 'pulse 1.5s ease-in-out infinite' }} />
                    }
                  </div>
                  <span className={styles.listProgressLabel}>{totalProg}/{isIndeterminate ? '??' : (totalEps || '?')} EP</span>
                </div>

                {/* Score */}
                <div className={styles.listScore} style={{ color: scoreColor }}>
                  {latest.score ? latest.score.toFixed(1) : '—'}
                </div>

                {/* Delete */}
                <button
                  className={styles.listDelete}
                  onClick={e => { e.stopPropagation(); handleDelete(latest.anime_id); }}
                >
                  <Trash2 size={13} />
                </button>
              </motion.div>
            );
          })}
        </div>
      ) : (
        /* ── GRID VIEW ─────────────────────────────────────────────────── */
        <div className={styles.collectionGrid}>
          {sortedGrouped.map(([series, items], idx) => {
            const latest = items[items.length - 1];  // newest season (sorted ascending by season_year)
            const isExpanded = expandedStack === series;

            const totalProg = items.reduce((sum, item) => sum + (localProgress[item.anime_id] !== undefined ? localProgress[item.anime_id] : (item.progress || 0)), 0);
            const totalEpsCount = items.reduce((sum, item) => sum + (item.episodes || 0), 0);
            // If the newest season is still airing (episodes unknown), progress is indeterminate
            const isIndeterminate = latest.episodes == null;
            const progressPercent = isIndeterminate ? null : Math.min(100, (totalProg / (totalEpsCount || 1)) * 100);

            return (
              <motion.div
                key={series}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: idx * 0.05 }}
                className={styles.stackWrapper}
              >
                {items.length > 1 && (
                  <>
                    <div className={styles.stackLayerDouble} />
                    <div className={styles.stackLayer} />
                  </>
                )}
                
                <MediaCard
                  layout="vertical"
                  title={series}
                  imageUrl={latest.image_url}
                  onClick={() => !isExpanded && router.push(`/anime/${latest.anime_id}`)}
                  className={styles.seriesCard}
                  overflow="visible"
                  showDefaultOverlay={false}
                >
                  <div className={styles.collectionOverlay}>
                    <button 
                      className={styles.purgeButton}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDelete(latest.anime_id);
                      }}
                      title="PURGE_INTEL"
                    >
                      <Trash2 size={14} />
                    </button>
                    <div className={styles.seriesTitle}>{series}</div>
                    <div className={styles.cardMetadata}>
                      <span className={styles.progressLabel}>
                        {activeTab === 'Completed' ? 'ARCHIVED // ' : 
                         activeTab === 'Watching' ? 'TRACKING // ' :
                         activeTab === 'On Hold' ? 'STALLED // ' :
                         activeTab === 'Dropped' ? 'SCRAPPED // ' :
                         activeTab === 'Plan to Watch' ? 'PLANNED // ' : ''}
                        {totalProg}/{totalEpsCount || "??"} EP
                      </span>
                      {items.length > 1 && (
                        <span 
                          className={styles.stackIndicator}
                          onClick={(e) => { 
                            e.stopPropagation(); 
                            setExpandedStack(isExpanded ? null : series); 
                          }}
                        >
                          {items.length} SEASONS
                          {isExpanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                        </span>
                      )}
                    </div>

                    {activeTab !== 'Plan to Watch' && items.length === 1 && (
                      <div className={styles.sliderContainer} onClick={(e) => e.stopPropagation()}>
                        <div style={{ display: 'flex', flexDirection: 'column', width: '100%', gap: '8px' }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                            <span style={{ fontSize: '10px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>PROGRESS</span>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                              <span style={{ fontSize: '10px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>SCORE</span>
                              <select
                                value={latest.score || 0}
                                onChange={(e) => handleScoreUpdate(latest.anime_id, parseFloat(e.target.value))}
                                className={styles.scoreSelect}
                              >
                                <option value={0}>-</option>
                                {[1,2,3,4,5,6,7,8,9,10].map(n => (
                                  <option key={n} value={n}>{n}</option>
                                ))}
                              </select>
                            </div>
                          </div>
                          <input 
                            type="range" 
                            min="0" 
                            max={latest.episodes || 12} 
                            value={localProgress[latest.anime_id] ?? (latest.progress || 0)}
                            onChange={(e) => setLocalProgress(prev => ({ ...prev, [latest.anime_id]: parseInt(e.target.value) }))}
                            onPointerUp={() => {
                              if (localProgress[latest.anime_id] !== undefined) {
                                handleProgressUpdate(latest.anime_id, localProgress[latest.anime_id]);
                              }
                            }}
                            className={styles.episodeSlider}
                          />
                        </div>
                      </div>
                    )}
                  </div>

                  <AnimatePresence>
                    {isExpanded && (
                      <motion.div 
                        initial={{ opacity: 0, scale: 0.95 }}
                        animate={{ opacity: 1, scale: 1 }}
                        exit={{ opacity: 0, scale: 0.95 }}
                        className={styles.stackDropdown}
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className={styles.dropdownHeader}>
                          <span className={styles.dropdownTitle}>SELECT SECTOR // ARCHIVE</span>
                          <button 
                            className={styles.closeDropdown}
                            onClick={() => setExpandedStack(null)}
                          >
                            <XCircle size={14} />
                          </button>
                        </div>
                        {items.map((item) => (
                          <div 
                            key={item.anime_id}
                            className={styles.dropdownItem}
                            onClick={() => router.push(`/anime/${item.anime_id}`)}
                          >
                            <div className={styles.dropdownItemContent}>
                              <span className={styles.dropdownItemTitle}>{item.title}</span>
                              <span className={styles.dropdownItemProgress}>
                                {activeTab === 'Completed' ? item.episodes : item.progress}/{item.episodes || '?'}
                              </span>
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                              <select
                                value={item.score || 0}
                                onChange={(e) => { e.stopPropagation(); handleScoreUpdate(item.anime_id, parseFloat(e.target.value)); }}
                                className={styles.scoreSelect}
                                onClick={(e) => e.stopPropagation()}
                              >
                                <option value={0}>-</option>
                                {[1,2,3,4,5,6,7,8,9,10].map(n => (
                                  <option key={n} value={n}>{n}</option>
                                ))}
                              </select>
                              <button 
                                className={styles.purgeSeason}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleDelete(item.anime_id);
                                }}
                              >
                                <Trash2 size={12} />
                              </button>
                            </div>
                          </div>
                        ))}
                      </motion.div>
                    )}
                  </AnimatePresence>

                  <div className={styles.progressBar}>
                    {progressPercent !== null
                      ? <div className={styles.progressFill} style={{ width: `${progressPercent}%`, background: activeTab === 'Completed' ? 'var(--accent-cyan)' : 'var(--primary-color)' }} />
                      : <div className={styles.progressFill} style={{ width: '40%', background: 'var(--text-dim)', opacity: 0.4, animation: 'pulse 1.5s ease-in-out infinite' }} />
                    }
                  </div>
                </MediaCard>
              </motion.div>
            );
          })}
        </div>
      )}
    </div>
  );
}
