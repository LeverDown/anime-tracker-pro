import { SeasonalClient } from './SeasonalClient';
import { Season } from '@/types/seasonal';
import { Suspense } from 'react';

/** Derive the current AniList anime season in UTC (Jan-Mar WINTER, then every 3 months). */
function getCurrentSeason(now: Date): Season {
  const month = now.getUTCMonth() + 1; // 1-12
  if (month <= 3)  return 'WINTER';
  if (month <= 6)  return 'SPRING';
  if (month <= 9)  return 'SUMMER';
  return 'FALL';
}

export default function SeasonalPage() {
  const now           = new Date();
  const currentYear   = now.getUTCFullYear();
  const currentSeason = getCurrentSeason(now);

  return (
    <Suspense fallback={<div className="loading-container">UPLINKING TO SEASONAL SECTOR...</div>}>
      <SeasonalClient 
        initialData={[]} 
        initialSeason={currentSeason}
        initialYear={currentYear} 
      />
    </Suspense>
  );
}
