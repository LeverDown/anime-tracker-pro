import { useEffect, useLayoutEffect, useSyncExternalStore } from 'react';

/**
 * useIsomorphicLayoutEffect Protocol
 * Prevents hydration mismatches by using useLayoutEffect only on the client.
 */
export const useIsomorphicLayoutEffect = typeof window !== 'undefined' ? useLayoutEffect : useEffect;

const emptySubscribe = () => () => {};

/**
 * useMounted Protocol
 * Safely tracks component mount state for client-only logic without cascading renders.
 */
export const useMounted = (): boolean => {
  return useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );
};
