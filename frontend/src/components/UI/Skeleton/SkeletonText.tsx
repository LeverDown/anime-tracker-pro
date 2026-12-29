"use client";

import React from 'react';
import styles from './Skeleton.module.css';

interface SkeletonTextProps {
  lines?: number;
  className?: string;
}

export const SkeletonText: React.FC<SkeletonTextProps> = ({
  lines = 1,
  className = ''
}) => {
  return (
    <div className={`${styles.skeletonText} ${className}`}>
      {Array.from({ length: lines }).map((_, i) => {
        const widths = [95, 80, 88, 72, 85];
        return (
          <div
            key={i}
            className={styles.textLine}
            style={{ width: `${widths[i % widths.length]}%` }}
          />
        );
      })}
    </div>
  );
};

export default SkeletonText;
