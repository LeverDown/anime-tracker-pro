import { useState, useCallback, useRef, useEffect } from 'react';
import type { BacklogEntry } from '@/types/backlog';

const DICE_FACES = ['⚀', '⚁', '⚂', '⚃', '⚄', '⚅'] as const;
const SPIN_DURATION_MS = 2200;
const DICE_INTERVAL_MS = 80;

export function useRoulette(pool: BacklogEntry[]) {
  const [isSpinning,  setIsSpinning]  = useState(false);
  const [result,      setResult]      = useState<BacklogEntry | null>(null);
  const [diceFace,    setDiceFace]    = useState<string>('⚄');
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const timeoutRef  = useRef<ReturnType<typeof setTimeout> | null>(null);
  const poolRef     = useRef<BacklogEntry[]>(pool);

  useEffect(() => {
    poolRef.current = pool;
  }, [pool]);

  const clearTimers = useCallback(() => {
    if (intervalRef.current) {
      clearInterval(intervalRef.current);
      intervalRef.current = null;
    }
    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      clearTimers();
    };
  }, [clearTimers]);

  const spin = useCallback(() => {
    if (isSpinning || pool.length === 0) return;

    clearTimers();
    setIsSpinning(true);
    setResult(null);

    let i = 0;
    intervalRef.current = setInterval(() => {
      setDiceFace(DICE_FACES[i % DICE_FACES.length]);
      i++;
    }, DICE_INTERVAL_MS);

    timeoutRef.current = setTimeout(() => {
      clearTimers();

      // Pick a random entry from the latest pool, guarding against empty/stale pools
      const activePool = poolRef.current;
      const chosen = activePool.length > 0
        ? (activePool[Math.floor(Math.random() * activePool.length)] ?? null)
        : null;
      setResult(chosen);
      setDiceFace(chosen ? '⚅' : '⚄');
      setIsSpinning(false);
    }, SPIN_DURATION_MS);
  }, [isSpinning, pool.length, clearTimers]);

  const reset = useCallback(() => {
    clearTimers();
    setIsSpinning(false);
    setResult(null);
    setDiceFace('⚄');
  }, [clearTimers]);

  return { isSpinning, result, diceFace, spin, reset };
}
