import { useMemo } from 'react';
import type { BacklogEntry, BacklogStats } from '@/types/backlog';

export function useBacklogStats(
  entries: BacklogEntry[],
  watchRatePerDay: number
): BacklogStats {
  return useMemo(() => {
    const nodeCount     = entries.length;
    const totalEpisodes = entries.reduce(
      (s, e) => s + Math.max(0, (e.episodes ?? 0) - (e.watchedEpisodes ?? 0)),
      0
    );
    const totalDays     = watchRatePerDay > 0
      ? totalEpisodes / watchRatePerDay
      : 0;
    const totalWeeks    = parseFloat((totalDays / 7).toFixed(1));
    const solarYears    = parseFloat((totalDays / 365).toFixed(2));
    const avgDaysPerSeries = nodeCount > 0
      ? parseFloat((totalDays / nodeCount).toFixed(1))
      : 0;
    const nextNode      = entries.length > 0 ? entries[0] : null;

    // Threat level considers both total time debt and queue node count
    // (so many 0/TBA-episode series don't falsely report LOW)
    const timeRank =
      totalWeeks < 4  ? 0 :
      totalWeeks < 12 ? 1 :
      totalWeeks < 26 ? 2 : 3;
    const nodeRank =
      nodeCount < 15 ? 0 :
      nodeCount < 30 ? 1 :
      nodeCount < 50 ? 2 : 3;
    const levels: BacklogStats['threatLevel'][] = ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'];
    const threatLevel = levels[Math.max(timeRank, nodeRank)];

    return {
      nodeCount,
      totalEpisodes,
      totalWeeks,
      solarYears,
      avgDaysPerSeries,
      nextNode,
      threatLevel,
    };
  }, [entries, watchRatePerDay]);
}
