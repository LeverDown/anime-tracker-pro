"use client";
import React, { useState, useEffect, useContext, JSX, useRef } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { motion, AnimatePresence } from 'framer-motion';
import { 
  Compass, Trophy, Calendar, 
  Library, Bell, LogOut, Activity, Sparkles,
  Users, BarChart3, Settings as SettingsIcon, Dices, ChevronDown, User,
  Menu, X
} from 'lucide-react';
import { AuthContext } from '../../app/AuthContext';
import { Button } from '../UI';
import styles from './navbar.module.css';
import { getUserProfile } from '@/api/user';
import { BACKEND_URL } from '@/api/client';
import { IntelContext } from '@/context/IntelContext';
import { AiringBellPanel } from './AiringBellPanel';
import { useMounted } from '@/hooks/useIsomorphicLayoutEffect';

interface NavbarProps {
  user?: string;
  pfp_url?: string;
}

/**
 * ANIHUB Navbar Protocol
 * Implements Top-Level Navigation with Tactical HUD aesthetics.
 */
export default function Navbar({ user: propUser, pfp_url }: NavbarProps = {}): JSX.Element {
  const auth        = useContext(AuthContext);
  const intel       = useContext(IntelContext);
  const contextUser = auth?.user;
  const user        = propUser || contextUser;
  const pathname    = usePathname();
  
  const mounted = useMounted();
  const [showBellPanel,       setShowBellPanel]       = useState<boolean>(false);
  const [showProfileDropdown, setShowProfileDropdown] = useState<boolean>(false);
  const [showMobileMenu,      setShowMobileMenu]      = useState<boolean>(false);

  const profileRef    = useRef<HTMLDivElement>(null);
  const bellRef       = useRef<HTMLDivElement>(null);
  const mobileNavRef  = useRef<HTMLDivElement>(null);

  const [profilePfp, setProfilePfp] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (!pfp_url && user) {
      getUserProfile(user).then(profile => {
        setProfilePfp(profile?.pfp_url);
      }).catch(err => console.error("Failed to load navbar pfp:", err));
    }
  }, [user, pfp_url]);

  const activePfp  = pfp_url || profilePfp;
  const resolvedPfp = activePfp 
    ? (activePfp.startsWith('/') ? `${BACKEND_URL}${activePfp}` : activePfp) 
    : undefined;

  const [now] = useState<number>(() => Math.floor(Date.now() / 1000));

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (profileRef.current && !profileRef.current.contains(event.target as Node)) {
        setShowProfileDropdown(false);
      }
      if (bellRef.current && !bellRef.current.contains(event.target as Node)) {
        setShowBellPanel(false);
      }
      if (mobileNavRef.current && !mobileNavRef.current.contains(event.target as Node)) {
        setShowMobileMenu(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);

    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setShowBellPanel(false);
        setShowProfileDropdown(false);
        setShowMobileMenu(false);
      }
    };
    document.addEventListener('keydown', handleEsc);

    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener('keydown', handleEsc);
    };
  }, []);

  const logout = (): void => {
    setShowProfileDropdown(false);
    void auth?.logout?.();
  };

  const handleBellClick = () => {
    const opening = !showBellPanel;
    setShowBellPanel(opening);
    if (opening) {
      // Clear unread badge when panel is opened
      intel?.clearUnread();
    }
  };

  if (!mounted) return <div className={styles.navbar} style={{ opacity: 0 }} />;

  const unreadCount = intel?.unreadCount ?? 0;

  // Determine if any episode is airing imminently (within 15 min) for bell glow
  const hasImminent = (intel?.upcomingEpisodes ?? []).some(ep => ep.airingAt - now <= 900 && ep.airingAt - now > -3600);

  const sensors = [
    { name: 'Discover',  icon: <Compass size={16} />,  path: '/discover'  },
    { name: 'Elite 100', icon: <Trophy size={16} />,   path: '/top'       },
    { name: 'Seasonal',  icon: <Sparkles size={16} />, path: '/seasonal'  },
    { name: 'Schedule',  icon: <Calendar size={16} />, path: '/schedule'  },
    { name: 'Community', icon: <Users size={16} />,    path: '/community' },
  ];

  return (
    <motion.nav 
      initial={{ y: -100 }}
      animate={{ y: 0 }}
      transition={{ type: 'spring', damping: 25, stiffness: 120 }}
      className={`${styles.navbar} rds-hatch`}
    >
      <Link href="/discover" className={styles.brand}>
        <div className={styles.logo} style={{ padding: '4px' }}>
          <Activity size={14} color="white" fill="white" />
        </div>
        <h1 className={styles.brandTitle}>
          ANI<span style={{ color: 'var(--primary-color)' }}>HUB</span>
        </h1>
      </Link>

      <div className={styles.navLinks}>
        {sensors.map((item, idx) => (
          <React.Fragment key={item.name}>
            {idx > 0 && <div className={styles.separator} style={{ width: '1px', height: '12px', background: 'var(--hud-footer-border)', margin: '0 4px' }} />}
            <Link 
              href={item.path} 
              className={`${styles.navLink} ${pathname === item.path ? styles.navLinkActive : ''}`}
            >
              {item.name}
            </Link>
          </React.Fragment>
        ))}
      </div>

      <div className={styles.userActions} ref={mobileNavRef}>
        {user ? (
          <>
            {/* ── Airing Bell ──────────────────────────────────────── */}
            <div className={styles.notifWrapper} ref={bellRef}>
              <Button
                variant="ghost"
                aria-label="Airing alerts"
                aria-expanded={showBellPanel}
                onClick={handleBellClick}
                icon={
                  <div style={{ position: 'relative', display: 'flex' }}>
                    {/* Bell icon — glows when imminent airing */}
                    <motion.div
                      animate={hasImminent ? {
                        filter: ['drop-shadow(0 0 4px var(--primary-color))', 'drop-shadow(0 0 10px var(--primary-color))', 'drop-shadow(0 0 4px var(--primary-color))'],
                      } : { filter: 'none' }}
                      transition={{ duration: 1.5, repeat: Infinity }}
                    >
                      <Bell
                        size={18}
                        color={hasImminent ? 'var(--primary-color)' : unreadCount > 0 ? 'var(--primary-color)' : 'var(--text-dim)'}
                        style={{ transition: 'color 0.3s' }}
                      />
                    </motion.div>

                    {/* Unread badge */}
                    <AnimatePresence>
                      {unreadCount > 0 && (
                        <motion.span
                          className={styles.badge}
                          initial={{ scale: 0 }}
                          animate={{ scale: 1 }}
                          exit={{ scale: 0 }}
                          transition={{ type: 'spring', damping: 10, stiffness: 300 }}
                        >
                          {unreadCount > 9 ? '9+' : unreadCount}
                        </motion.span>
                      )}
                    </AnimatePresence>
                  </div>
                }
              />

              <AnimatePresence>
                {showBellPanel && (
                  <AiringBellPanel onClose={() => setShowBellPanel(false)} />
                )}
              </AnimatePresence>
            </div>

            {/* ── Profile Dropdown ─────────────────────────────────── */}
            <div style={{ position: 'relative' }} ref={profileRef}>
              <button
                type="button"
                aria-haspopup="menu"
                aria-expanded={showProfileDropdown}
                aria-label="Account menu"
                className={styles.profileButton}
                onClick={() => setShowProfileDropdown(!showProfileDropdown)}
              >
                <div className={styles.avatar}>
                  {resolvedPfp ? (
                    <img
                      src={resolvedPfp}
                      alt={user}
                      style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: '50%' }}
                      onError={(e) => {
                        e.currentTarget.style.display = 'none';
                        (e.currentTarget.nextElementSibling as HTMLElement).style.display = 'flex';
                      }}
                    />
                  ) : null}
                  <span style={{ display: resolvedPfp ? 'none' : 'flex', alignItems: 'center', justifyContent: 'center', width: '100%', height: '100%' }}>
                    {user ? user[0].toUpperCase() : ''}
                  </span>
                </div>
                <span className={styles.userName}>{user}</span>
                <ChevronDown size={14} color="var(--text-dark)" aria-hidden="true" />
              </button>

              <AnimatePresence>
                {showProfileDropdown && (
                  <motion.div 
                    initial={{ opacity: 0, scale: 0.95, y: 10 }}
                    animate={{ opacity: 1, scale: 1, y: 0 }}
                    exit={{ opacity: 0, scale: 0.95, y: 10 }}
                    className={styles.dropdown}
                  >
                    <div className={styles.dropdownHeader}>
                      <span className={styles.dropdownLabel}>MEMBER_ZONE</span>
                    </div>
                    
                    <Link href="/collection" className={styles.dropdownItem} onClick={() => setShowProfileDropdown(false)}>
                      <Library size={16} />
                      My Collection
                    </Link>
                    
                    <Link href="/backlog" className={`${styles.dropdownItem} ${styles.nestedItem}`} onClick={() => setShowProfileDropdown(false)}>
                      <Dices size={14} />
                      Backlog Roulette
                    </Link>

                    <Link href="/stats" className={styles.dropdownItem} onClick={() => setShowProfileDropdown(false)}>
                      <BarChart3 size={16} />
                      Stats
                    </Link>

                    <Link href="/settings" className={styles.dropdownItem} onClick={() => setShowProfileDropdown(false)}>
                      <SettingsIcon size={16} />
                      Settings
                    </Link>

                    <div className={styles.dropdownDivider} />

                    <Link href={`/profile/${user}`} className={styles.dropdownItem} onClick={() => setShowProfileDropdown(false)}>
                      <User size={16} />
                      Profile Page
                    </Link>

                    <button className={`${styles.dropdownItem} ${styles.dropdownItemPrimary}`} onClick={logout}>
                      <LogOut size={16} />
                      Terminate Session
                    </button>
                    {/* Tactical Scanline */}
                    <div className={styles.scanline} />
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          </>
        ) : (
          <Link href="/">
            <Button variant="primary" size="sm">
              INITIALIZE_SESSION
            </Button>
          </Link>
        )}

        <button
          type="button"
          className={styles.mobileMenuBtn}
          aria-label={showMobileMenu ? 'Close navigation menu' : 'Open navigation menu'}
          aria-expanded={showMobileMenu}
          onClick={() => {
            setShowMobileMenu((v) => !v);
            setShowBellPanel(false);
            setShowProfileDropdown(false);
          }}
        >
          {showMobileMenu ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
        </button>

        <AnimatePresence>
          {showMobileMenu && (
            <motion.div
              initial={{ opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8 }}
              className={styles.mobileMenu}
            >
              {sensors.map((item) => (
                <Link
                  key={item.name}
                  href={item.path}
                  className={`${styles.mobileNavLink} ${pathname === item.path ? styles.navLinkActive : ''}`}
                  onClick={() => setShowMobileMenu(false)}
                >
                  {item.icon}
                  {item.name}
                </Link>
              ))}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
      {/* Global Navbar Scanline */}
      <div className={styles.scanline} style={{ opacity: 0.03, height: '2px', top: 'auto', bottom: 0 }} />
    </motion.nav>
  );
}
