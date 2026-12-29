"use client";

import React from 'react';
import { useSearchParams, useRouter, usePathname } from 'next/navigation';
import { SortMode, ViewMode } from '@/types/seasonal';
import { Search } from 'lucide-react';

export const useSeasonalFilters = () => {
  const searchParams = useSearchParams();
  const router       = useRouter();
  const pathname     = usePathname();

  const genre  = searchParams.get('genre') || 'ALL';
  const sortBy = (searchParams.get('sort') as SortMode) || 'SCORE';
  const viewMode = (searchParams.get('view') as ViewMode) || 'GRID';
  const search = searchParams.get('search') || '';

  const setFilter = (key: string, value: string) => {
    const params = new URLSearchParams(searchParams.toString());
    if (!value || value === 'ALL') {
      params.delete(key);
    } else {
      params.set(key, value);
    }
    router.push(`${pathname}?${params.toString()}`, { scroll: false });
  };

  return {
    genre,
    sortBy,
    viewMode,
    search,
    setGenre:    (g: string)    => setFilter('genre',  g),
    setSortBy:   (s: SortMode) => setFilter('sort',   s),
    setViewMode: (v: ViewMode) => setFilter('view',   v),
    setSearch:   (q: string)   => setFilter('search', q),
  };
};

const GENRES = [
  'ALL', 'ACTION', 'ADVENTURE', 'COMEDY', 'DRAMA', 'FANTASY', 'ROMANCE',
  'SCI-FI', 'HORROR', 'MYSTERY', 'THRILLER', 'PSYCHOLOGICAL', 'MECHA',
  'SPORTS', 'SUPERNATURAL', 'SLICE OF LIFE', 'ISEKAI',
];
const SORTS: SortMode[] = ['SCORE', 'POPULARITY', 'AIRTIME'];
const VIEWS: ViewMode[] = ['GRID', 'LIST'];

export const FilterBar: React.FC = () => {
  const { genre, sortBy, viewMode, search, setGenre, setSortBy, setViewMode, setSearch } = useSeasonalFilters();

  const chipStyle = (active: boolean): React.CSSProperties => ({
    fontSize: '11px',
    fontWeight: 900,
    padding: '3px 9px',
    border: '1px solid',
    borderRadius: 0,
    cursor: 'pointer',
    transition: 'all 100ms',
    letterSpacing: '0.05em',
    fontFamily: 'var(--font-mono)',
    color:       active ? 'var(--chip-active-color)' : 'var(--chip-color)',
    borderColor: active ? 'var(--chip-active-border)' : 'var(--chip-border)',
    background:  active ? 'var(--chip-active-bg)'    : 'transparent',
    boxShadow:   active ? '0 0 12px var(--glow-border)' : 'none',
    textTransform: 'uppercase',
    whiteSpace: 'nowrap',
  });

  const categoryLabelStyle: React.CSSProperties = {
    fontSize: '10px',
    fontWeight: 900,
    color: 'var(--chip-category-color)',
    fontFamily: 'var(--font-mono)',
    letterSpacing: '0.1em',
    textTransform: 'uppercase',
    flexShrink: 0,
  };

  const separatorStyle: React.CSSProperties = {
    width: '1px',
    height: '14px',
    background: 'var(--chip-border)',
    margin: '0 4px',
    flexShrink: 0,
  };

  return (
    <div style={{
      borderBottom: '1px solid var(--hud-footer-border)',
      background: 'var(--packet-bg)',
    }}>
      {/* Row 1: Genre filter (scrollable) */}
      <div style={{
        padding: '6px 14px',
        display: 'flex',
        alignItems: 'center',
        gap: '6px',
        overflowX: 'auto',
        borderBottom: '1px solid var(--hud-footer-border)',
        scrollbarWidth: 'none',
      }}>
        <span style={categoryLabelStyle}>GENRE//</span>
        {GENRES.map(g => (
          <div
            key={g}
            onClick={() => setGenre(g)}
            style={chipStyle(genre === g)}
          >
            {g}
          </div>
        ))}
      </div>

      {/* Row 2: Sort, View, Search */}
      <div style={{
        padding: '6px 14px',
        display: 'flex',
        alignItems: 'center',
        gap: '6px',
        flexWrap: 'wrap',
      }}>
        <span style={categoryLabelStyle}>SORT//</span>
        {SORTS.map(s => (
          <div
            key={s}
            onClick={() => setSortBy(s)}
            style={chipStyle(sortBy === s)}
          >
            {s}
          </div>
        ))}

        <div style={separatorStyle} />

        <span style={categoryLabelStyle}>VIEW//</span>
        {VIEWS.map(v => (
          <div
            key={v}
            onClick={() => setViewMode(v)}
            style={chipStyle(viewMode === v)}
          >
            {v}
          </div>
        ))}

        <div style={separatorStyle} />

        {/* Search box */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flex: 1, minWidth: '140px', maxWidth: '260px' }}>
          <Search size={11} color="var(--chip-category-color)" style={{ flexShrink: 0 }} />
          <input
            type="text"
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="SEARCH TITLES..."
            style={{
              background: 'transparent',
              border: '1px solid var(--chip-border)',
              color: 'var(--text-main)',
              fontFamily: 'var(--font-mono)',
              fontSize: '11px',
              fontWeight: 700,
              padding: '3px 8px',
              outline: 'none',
              width: '100%',
              letterSpacing: '0.04em',
              borderRadius: 0,
            }}
          />
          {search && (
            <button
              onClick={() => setSearch('')}
              style={{
                background: 'none',
                border: 'none',
                color: 'var(--text-dark)',
                cursor: 'pointer',
                fontFamily: 'var(--font-mono)',
                fontSize: '10px',
                flexShrink: 0,
                padding: '0 2px',
              }}
            >
              ✕
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
