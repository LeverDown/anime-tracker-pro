"use client";
import React, { JSX } from 'react';
import Link from 'next/link';
import { motion } from 'framer-motion';
import { Users, RefreshCw } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import api from '../../api/client';
import { Button } from '../../components/UI';
import { useMounted } from '@/hooks/useIsomorphicLayoutEffect';
import styles from './community.module.css';

interface CommunityActivity {
  username: string;
  action: string;
  anime_title: string;
  anime_id: number | null;
  timestamp: string | null;
}

export default function CommunityPage(): JSX.Element {
  const mounted = useMounted();
  const {
    data: activities = [],
    isPending: loading,
    isError: error,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: ['community', 'feed'],
    queryFn: async () => {
      const res = await api.get<{ data: CommunityActivity[] }>('/community/feed');
      return res.data?.data ?? [];
    },
    enabled: mounted,
  });

  if (!mounted) return <div className={styles.skeletonCard} />;

  return (
    <div className={`${styles.container} rds-hatch`}>
      <header className={styles.header}>
        <div className={styles.headerTop} style={{ display: 'flex', flexWrap: 'wrap', gap: '8px 16px', justifyContent: 'space-between', alignItems: 'center' }}>
          <h1 className={styles.title}>
            <span className={styles.titlePrefix}>{"//"}</span> COMMUNITY_HUB
          </h1>
          <div style={{ display: 'flex', gap: '16px', fontFamily: 'var(--font-mono)', fontSize: '11px', color: 'var(--text-dim)', letterSpacing: '0.1em' }}>
            <span><Users size={14} /> SECTOR // PUBLIC_ACTIVITY</span>
          </div>
        </div>

        <div className={styles.toolbar}>
          <div className={styles.toolbarLabel}>
            INTEL_STATUS // {loading ? 'SYNCING...' : error ? 'OFFLINE' : `${activities.length} EVENTS`}
          </div>
          <div style={{ flex: 1 }} />
          <Button variant="secondary" onClick={() => refetch()} disabled={isFetching} icon={<RefreshCw size={12} />}>
            {isFetching ? 'REFRESHING...' : 'REFRESH //'}
          </Button>
        </div>
      </header>

      <div className={styles.feedContainer}>
        {loading ? (
          Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className={styles.skeletonCard} />
          ))
        ) : error ? (
          <div className={styles.emptyState} style={{ display: 'flex', flexDirection: 'column', gap: '16px', alignItems: 'center' }}>
            <p className={styles.emptyText} style={{ color: 'var(--accent-crimson, #ef4444)' }}>
              COMMUNITY_UPLINK_FAILED // UNABLE TO LOAD PUBLIC FEED.
            </p>
            <Button variant="secondary" onClick={() => refetch()} disabled={isFetching}>
              {isFetching ? 'RETRYING...' : 'RETRY //'}
            </Button>
          </div>
        ) : activities.length === 0 ? (
          <div className={styles.emptyState}>
            <p className={styles.emptyText}>NO RECENT PUBLIC ACTIVITY DETECTED IN THE SECTOR.</p>
          </div>
        ) : (
          activities.map((act, i) => (
            <motion.div
              key={`${act.username}-${act.anime_id ?? 'na'}-${act.timestamp ?? i}`}
              initial={{ opacity: 0, y: 15 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.03 }}
            >
              <div className={styles.activityCard}>
                <div className={styles.activityLayout}>
                  <Link href={`/profile/${encodeURIComponent(act.username)}`} className={styles.avatar}>
                    {act.username ? act.username[0].toUpperCase() : '?'}
                  </Link>
                  <div className={styles.mainContent}>
                    <div className={styles.headerRow}>
                      <div>
                        <Link href={`/profile/${encodeURIComponent(act.username)}`} className={styles.userLabel}>
                          {act.username}
                        </Link>
                        <span className={styles.actionLabel}>
                          {act.action?.toUpperCase()}
                        </span>
                      </div>
                      {act.timestamp && (
                        <span className={styles.timestamp}>
                          SYNC_TIME // {new Date(act.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                        </span>
                      )}
                    </div>

                    {act.anime_id ? (
                      <Link href={`/anime/${act.anime_id}`} className={styles.subjectPanel} style={{ display: 'block', textDecoration: 'none' }}>
                        <span className={styles.subjectTitle}>{act.anime_title?.toUpperCase()}</span>
                      </Link>
                    ) : (
                      <div className={styles.subjectPanel}>
                        <span className={styles.subjectTitle}>{act.anime_title?.toUpperCase()}</span>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </motion.div>
          ))
        )}
      </div>
    </div>
  );
}
