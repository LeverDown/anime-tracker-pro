import { SeasonalClient } from './SeasonalClient';
import { Season } from '@/types/seasonal';
import { Suspense } from 'react';

/** Derive the current anime season from the current month. */
function getCurrentSeason(): Season {
  const month = new Date().getMonth() + 1; // 1-12
  if (month <= 3)  return 'WINTER';
  if (month <= 6)  return 'SPRING';
  if (month <= 9)  return 'SUMMER';
  return 'FALL';
}

export default function SeasonalPage() {
  const currentYear   = new Date().getFullYear();
  const currentSeason = getCurrentSeason();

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
