'use client';

import { useContext } from 'react';
import { useRouter } from 'next/navigation';
import { AuthContext } from '@/app/AuthContext';
import { useBacklogList, useUserPreferences, useUpdateAnimeStatus } from '@/hooks/useBacklog';
import { useBacklogStats } from '@/hooks/useBacklogStats';
import { useBacklogFilter } from '@/hooks/useBacklogFilter';
import { useRoulette } from '@/hooks/useRoulette';
import { useWatchRate } from '@/hooks/useWatchRate';
import { StatCluster } from './StatCluster';
import { BacklogDump } from './BacklogDump';
import { NeuralRoulette } from './NeuralRoulette';
import { ThreatAssessment } from './ThreatAssessment';
import { BacklogSkeleton } from './BacklogSkeleton';
import { BacklogError } from './BacklogError';
import { HUDFooter } from './HUDFooter';
import styles from './backlog.module.css';

export function BacklogClient() {
  const router = useRouter();
  const auth = useContext(AuthContext);
  const authLoading = auth?.loading ?? true;

  // ── Data fetching ──────────────────────────────────────
  const { data: entries = [], isLoading, isError } = useBacklogList();
  const { data: prefs } = useUserPreferences();
  const { mutate: updateStatus } = useUpdateAnimeStatus();

  // ── Local interactive state ────────────────────────────
  const { watchRate, setWatchRate } = useWatchRate(prefs?.watchRatePerDay, auth?.user);
  const stats = useBacklogStats(entries, watchRate);
  const {
    sortMode, setSortMode,
    activeGenres, toggleGenre,
    allGenres, genreFilteredEntries, filteredEntries,
  } = useBacklogFilter(entries);

  // Roulette uses the GENRE-filtered pool (not the sort-filtered one)
  const roulettePool = genreFilteredEntries;
  const { isSpinning, result, diceFace, spin, reset } = useRoulette(roulettePool);

  // ── Actions ────────────────────────────────────────────
  function handleStart(id: string | number) {
    updateStatus({ id, status: 'WATCHING' });
  }

  function handleInitializeUplink() {
    if (!result) return;
    updateStatus({ id: result.id, status: 'WATCHING' });
    reset();
  }

  function handleIntel(id: string | number) {
    const cleanId = typeof id === 'string' ? id.replace(/^(anilist_|mal_)/, '') : id;
    router.push(`/anime/${cleanId}`);
  }

  // ── Loading & Error states ─────────────────────────────
  if (authLoading || isLoading) {
    return (
      <>
        <BacklogSkeleton />
        <HUDFooter section="BACKLOG" count={0} />
      </>
    );
  }

  if (!auth?.user) {
    return (
      <>
        <div style={{ padding: '48px', fontFamily: 'var(--font-mono)', fontSize: '12px' }}>
          PLEASE INITIALIZE SESSION TO ACCESS BACKLOG.
        </div>
        <HUDFooter section="BACKLOG" count={0} />
      </>
    );
  }
  if (isError) {
    return (
      <>
        <BacklogError />
        <HUDFooter section="BACKLOG" count={0} />
      </>
    );
  }

  return (
    <div className={styles.backlogPage}>
      <StatCluster
        stats={stats}
        watchRate={watchRate}
        onWatchRateChange={setWatchRate}
      />
      
      <div className={styles.layout}>
        <div className={styles.leftCol}>
          <BacklogDump
            entries={filteredEntries}
            sortMode={sortMode}
            onSortChange={setSortMode}
            activeGenres={activeGenres}
            onGenreToggle={toggleGenre}
            allGenres={allGenres}
            onStart={handleStart}
            onIntel={handleIntel}
          />
        </div>
        
        <div className={styles.rightCol}>
          <NeuralRoulette
            pool={roulettePool}
            allGenres={allGenres}
            activeGenres={activeGenres}
            onGenreToggle={toggleGenre}
            isSpinning={isSpinning}
            result={result}
            diceFace={diceFace}
            onSpin={spin}
            onInitializeUplink={handleInitializeUplink}
            onRespin={spin}
          />
          <ThreatAssessment
            stats={stats}
            entries={entries}
          />
        </div>
      </div>
      <HUDFooter section="BACKLOG" count={entries.length} />
    </div>
  );
}
