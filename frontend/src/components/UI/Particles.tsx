"use client";

import React, { useMemo } from 'react';
import { motion } from 'framer-motion';

interface ParticlesProps {
  count?: number;
  color?: string;
  minSize?: number;
  maxSize?: number;
  className?: string;
}

export const Particles: React.FC<ParticlesProps> = ({
  count = 20,
  color = 'var(--primary-color)',
  minSize = 2,
  maxSize = 6,
  className = ''
}) => {
  const particles = useMemo(() => {
    const pseudoRandom = (seed: number) => {
      const x = Math.sin(seed + 1) * 10000;
      return x - Math.floor(x);
    };

    return Array.from({ length: count }, (_, i) => ({
      id: i,
      size: pseudoRandom(i * 6 + 0) * (maxSize - minSize) + minSize,
      left: pseudoRandom(i * 6 + 1) * 100,
      top: pseudoRandom(i * 6 + 2) * 100,
      duration: pseudoRandom(i * 6 + 3) * 20 + 10,
      delay: pseudoRandom(i * 6 + 4) * 20,
      opacity: pseudoRandom(i * 6 + 5) * 0.3 + 0.1,
    }));
  }, [count, minSize, maxSize]);

  return (
    <div className={className} style={{ position: 'absolute', inset: 0, overflow: 'hidden', pointerEvents: 'none' }}>
      {particles.map(p => (
        <motion.div
          key={p.id}
          initial={{
            x: `${p.left}%`,
            y: `${p.top}%`,
            opacity: 0,
          }}
          animate={{
            y: [`${p.top}%`, `${p.top - 30}%`, `${p.top}%`],
            opacity: [0, p.opacity, 0],
          }}
          transition={{
            duration: p.duration,
            repeat: Infinity,
            delay: p.delay,
            ease: "linear",
          }}
          style={{
            position: 'absolute',
            width: p.size,
            height: p.size,
            borderRadius: '50%',
            background: color,
            filter: `blur(${p.size > 4 ? 1 : 0}px)`,
          }}
        />
      ))}
    </div>
  );
};

export default Particles;
