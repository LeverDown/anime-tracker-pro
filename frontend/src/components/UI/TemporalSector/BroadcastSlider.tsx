"use client";

import React from 'react';
import { motion, AnimatePresence, useReducedMotion, Variants } from 'framer-motion';
import { RDS_EASE_EXPO } from '@/animations/motions';

interface BroadcastSliderProps {
  activeDay: string;
  onDayChange: (day: string) => void;
  direction?: 1 | -1;
  /** The actual calendar today name — used to render a ● TODAY indicator */
  todayName?: string;
}

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

export const BroadcastSlider: React.FC<BroadcastSliderProps> = ({
  activeDay,
  onDayChange,
  direction = 1,
  todayName,
}) => {
  const reduced = useReducedMotion();
  const dur = (n: number) => reduced ? 0 : n;

  const variants: Variants = {
    enter: (dir: number) => ({
      x: dir > 0 ? 48 : -48,
      opacity: 0,
    }),
    center: {
      x: 0,
      opacity: 1,
      transition: { duration: dur(0.26), ease: RDS_EASE_EXPO },
    },
    exit: (dir: number) => ({
      x: dir < 0 ? 48 : -48,
      opacity: 0,
      transition: { duration: dur(0.16) },
    }),
  };

  return (
    <div style={{
      background: 'var(--hud-topbar-bg)',
      borderBottom: 'var(--sector-border)',
      padding: '10px 14px',
      display: 'flex',
      gap: '4px',
      position: 'relative',
      overflow: 'visible',
    }}>
      <AnimatePresence mode="wait" custom={direction}>
        <motion.div
          key={activeDay}
          custom={direction}
          variants={variants}
          initial="enter"
          animate="center"
          exit="exit"
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            width: '100%',
            gap: '4px',
          }}
        >
          {DAYS.map((day) => {
            const isActive  = day === activeDay;
            const isToday   = day === todayName;
            const shortName = day.substring(0, 3).toUpperCase();
            
            return (
              <button
                key={day}
                type="button"
                aria-pressed={isActive}
                onClick={() => onDayChange(day)}
                style={{
                  flex: '1 1 88px',
                  minHeight: '44px',
                  padding: '8px 6px',
                  textAlign: 'center',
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
                  fontSize: '12px',
                  fontWeight: 950,
                  letterSpacing: '0.06em',
                  textTransform: 'uppercase',
                  color: isActive ? 'var(--sector-label-active)' : 'var(--sector-label-inactive)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: '5px',
                }}>
                  {day.toUpperCase()}
                  {/* Today indicator dot */}
                  {isToday && (
                    <motion.span
                      animate={{ opacity: [1, 0.3, 1] }}
                      transition={{ duration: 1.2, repeat: Infinity }}
                      style={{
                        display: 'inline-block',
                        width: 5,
                        height: 5,
                        borderRadius: '50%',
                        background: 'var(--primary-color)',
                        boxShadow: '0 0 6px var(--primary-color)',
                        flexShrink: 0,
                      }}
                    />
                  )}
                </span>
                <span style={{
                  fontSize: '10px',
                  fontWeight: 700,
                  display: 'block',
                  marginTop: '2px',
                  color: isActive ? 'var(--sector-year-active)' : 'var(--sector-year-inactive)',
                  letterSpacing: '0.1em',
                  fontFamily: 'var(--font-mono)',
                }}>
                  {isToday ? '● TODAY' : `${shortName} // SECTOR`}
                </span>
                {isActive && (
                  <motion.div
                    layoutId="dayIndicator"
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
