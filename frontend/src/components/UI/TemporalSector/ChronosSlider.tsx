"use client";

import React from 'react';
import { motion, AnimatePresence, useReducedMotion, Variants } from 'framer-motion';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { Season } from '@/types/seasonal';
import { RDS_EASE_EXPO } from '@/animations/motions';

interface ChronosSliderProps {
  activeSector: Season;
  activeYear: number;
  onSectorChange: (s: Season, y: number) => void;
  direction?: 1 | -1;
}

const SEASONS: Season[] = ['WINTER', 'SPRING', 'SUMMER', 'FALL'];

const MIN_YEAR = new Date().getFullYear() - 10;
const MAX_YEAR = new Date().getFullYear() + 1;

const SEASON_ICON: Record<Season, string> = {
  WINTER: '❄',
  SPRING: '🌸',
  SUMMER: '☀',
  FALL: '🍂',
};

export const ChronosSlider: React.FC<ChronosSliderProps> = ({
  activeSector,
  activeYear,
  onSectorChange,
  direction = 1
}) => {
  const reduced = useReducedMotion();
  const dur = (n: number) => reduced ? 0 : n;

  const variants: Variants = {
    enter: (dir: number) => ({
      x: dir > 0 ? 48 : -48,
      opacity: 0
    }),
    center: {
      x: 0,
      opacity: 1,
      transition: { duration: dur(0.26), ease: RDS_EASE_EXPO }
    },
    exit: (dir: number) => ({
      x: dir < 0 ? 48 : -48,
      opacity: 0,
      transition: { duration: dur(0.16) }
    })
  };

  const handleSeasonClick = (season: Season) => {
    onSectorChange(season, activeYear);
  };

  const changeYear = (delta: number) => {
    const next = activeYear + delta;
    if (next < MIN_YEAR || next > MAX_YEAR) return;
    onSectorChange(activeSector, next);
  };

  const canGoBack    = activeYear > MIN_YEAR;
  const canGoForward = activeYear < MAX_YEAR;

  const arrowStyle = (enabled: boolean): React.CSSProperties => ({
    background: 'none',
    border: '1px solid',
    borderColor: enabled ? 'var(--sector-active-border)' : 'var(--hud-footer-border)',
    color: enabled ? 'var(--sector-label-active)' : 'var(--text-dark)',
    cursor: enabled ? 'pointer' : 'not-allowed',
    padding: '0 10px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    height: '100%',
    minHeight: '44px',
    minWidth: '40px',
    transition: 'all 150ms',
    flexShrink: 0,
    opacity: enabled ? 1 : 0.3,
  });

  return (
    <div style={{
      background: 'var(--hud-topbar-bg)',
      borderBottom: 'var(--sector-border)',
      padding: '10px 14px',
      display: 'flex',
      flexWrap: 'wrap',
      alignItems: 'stretch',
      gap: '6px 4px',
      position: 'relative',
      overflow: 'visible',
    }}>
      {/* Year back arrow */}
      <button
        type="button"
        aria-label={canGoBack ? `Go to ${activeYear - 1}` : 'Cannot go further back'}
        onClick={() => changeYear(-1)}
        disabled={!canGoBack}
        style={arrowStyle(canGoBack)}
        title={canGoBack ? `Go to ${activeYear - 1}` : 'Cannot go further back'}
      >
        <ChevronLeft size={14} aria-hidden="true" />
      </button>

      {/* Year label */}
      <div style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '0 12px',
        fontFamily: 'var(--font-mono)',
        fontSize: '13px',
        fontWeight: 900,
        color: 'var(--sector-year-active)',
        letterSpacing: '0.1em',
        flexShrink: 0,
        border: '1px solid var(--hud-footer-border)',
        minWidth: '64px',
        userSelect: 'none',
      }}>
        {activeYear}
      </div>

      {/* Forward arrow */}
      <button
        type="button"
        aria-label={canGoForward ? `Go to ${activeYear + 1}` : 'Cannot navigate to future seasons'}
        onClick={() => changeYear(1)}
        disabled={!canGoForward}
        style={arrowStyle(canGoForward)}
        title={canGoForward ? `Go to ${activeYear + 1}` : 'Cannot navigate to future seasons'}
      >
        <ChevronRight size={14} aria-hidden="true" />
      </button>

      {/* Season tabs */}
      <AnimatePresence mode="wait" custom={direction}>
        <motion.div
          key={`${activeSector}-${activeYear}`}
          custom={direction}
          variants={variants}
          initial="enter"
          animate="center"
          exit="exit"
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            flex: '1 1 240px',
            gap: '4px',
          }}
        >
          {SEASONS.map((season) => {
            const isActive = season === activeSector;
            return (
              <button
                key={season}
                type="button"
                aria-pressed={isActive}
                onClick={() => handleSeasonClick(season)}
                className="cseg"
                style={{
                  flex: '1 1 76px',
                  minHeight: '44px',
                  padding: '7px 6px',
                  textAlign: 'center' as const,
                  border: '1px solid transparent',
                  borderRadius: 0,
                  cursor: 'pointer',
                  transition: 'all 150ms',
                  background: isActive ? 'var(--sector-active-bg)' : 'hsla(var(--primary-hsl) / 0)',
                  borderColor: isActive ? 'var(--sector-active-border)' : 'hsla(var(--primary-hsl) / 0)',
                  position: 'relative',
                }}
              >
                <span style={{
                  fontFamily: 'var(--font-mono)',
                  fontSize: '11px',
                  fontWeight: 900,
                  letterSpacing: '0.08em',
                  textTransform: 'uppercase',
                  color: isActive ? 'var(--sector-label-active)' : 'var(--sector-label-inactive)',
                  display: 'block',
                }}>
                  {SEASON_ICON[season]} {season}
                </span>
                {isActive && (
                  <motion.div
                    layoutId="indicator"
                    style={{
                      position: 'absolute',
                      bottom: 0,
                      left: 0,
                      right: 0,
                      height: '1px',
                      background: 'var(--sector-indicator)'
                    }}
                    initial={{ width: 0 }}
                    animate={{ width: '100%' }}
                    transition={{ duration: dur(0.2), ease: 'easeOut' }}
                  />
                )}
              </button>
            );
          })}
        </motion.div>
      </AnimatePresence>
    </div>
  );
};
