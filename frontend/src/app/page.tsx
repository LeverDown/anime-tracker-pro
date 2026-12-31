"use client";
import React, { useState, useContext, useEffect, JSX } from 'react';
import axios from 'axios';
import { useRouter } from 'next/navigation';
import { motion, useReducedMotion } from 'framer-motion';
import { CircleAlert, CircleCheck } from 'lucide-react';
import { AuthContext } from './AuthContext';
import { useLogin, useRegister } from '@/hooks/queries/useUser';
import { useMounted } from '@/hooks/useIsomorphicLayoutEffect';
import { usePosterUrls } from './posters';
import styles from './login.module.css';

const COLUMNS = 8;
const TILES_PER_COLUMN = 6;

interface Notice {
  tone: 'error' | 'success';
  text: string;
}

function errorText(err: unknown, isRegister: boolean): string {
  const fallback = isRegister
    ? "We couldn't create your account. Try again."
    : "We couldn't sign you in. Try again.";
  if (!axios.isAxiosError<{ detail?: unknown }>(err)) return fallback;
  if (!err.response) return "Can't reach the server. Check your connection and try again.";
  if (err.response.status === 429) return 'Too many attempts. Wait a minute and try again.';
  if (!isRegister && err.response.status === 401) {
    return "That username and password don't match. Try again.";
  }
  const { detail } = err.response.data ?? {};
  return typeof detail === 'string' ? detail : fallback;
}

function PosterWall({ urls }: { urls: string[] }): JSX.Element {
  return (
    <div className={styles.wall} aria-hidden="true">
      {Array.from({ length: COLUMNS }, (_, column) => (
        <div key={column} className={styles.column}>
          {Array.from({ length: TILES_PER_COLUMN }, (_, row) => (
            <div
              key={row}
              className={styles.poster}
              style={{ backgroundImage: `url("${urls[(column * TILES_PER_COLUMN + row) % urls.length]}")` }}
            />
          ))}
        </div>
      ))}
    </div>
  );
}

export default function LoginPage(): JSX.Element {
  const [isRegister, setIsRegister] = useState<boolean>(false);
  const [username, setUsername] = useState<string>('');
  const [password, setPassword] = useState<string>('');
  const [email, setEmail] = useState<string>('');
  const [showPassword, setShowPassword] = useState<boolean>(false);
  const [notice, setNotice] = useState<Notice | null>(null);

  const mounted = useMounted();
  const reduceMotion = useReducedMotion();
  const posters = usePosterUrls();
  const auth = useContext(AuthContext);
  const router = useRouter();

  const user = auth?.user;

  useEffect(() => {
    if (user && mounted) {
      router.push('/discover');
    }
  }, [user, router, mounted]);

  const { mutate: login, isPending: loginLoading } = useLogin();
  const { mutate: register, isPending: registerLoading } = useRegister();
  const loading = loginLoading || registerLoading;

  const handleSubmit = (e: React.FormEvent): void => {
    e.preventDefault();
    setNotice(null);

    if (!username || !password || (isRegister && !email)) {
      setNotice({ tone: 'error', text: 'Fill in all the fields to continue.' });
      return;
    }

    if (isRegister) {
      register({ username, password, email }, {
        onSuccess: () => {
          setIsRegister(false);
          setPassword('');
          setNotice({ tone: 'success', text: 'Account created. Sign in to continue.' });
        },
        onError: (err) => setNotice({ tone: 'error', text: errorText(err, true) }),
      });
    } else {
      login({ username, password }, {
        onSuccess: (data) => {
          if (auth?.login) {
            auth.login(data.username);
            router.push('/discover');
          }
        },
        onError: (err) => setNotice({ tone: 'error', text: errorText(err, false) }),
      });
    }
  };

  const toggleMode = (): void => {
    setIsRegister(!isRegister);
    setShowPassword(false);
    setNotice(null);
  };

  if (!mounted) return <div className={styles.page} />;

  const submitLabel = isRegister
    ? loading ? 'Creating account…' : 'Create account'
    : loading ? 'Signing in…' : 'Sign in';

  return (
    <div className={styles.page}>
      {posters.length > 0 && <PosterWall urls={posters} />}
      <div className={styles.scrim} aria-hidden="true" />

      <div className={styles.center}>
        <motion.div
          className={styles.card}
          initial={reduceMotion ? false : { opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3, ease: 'easeOut' }}
        >
          <div className={styles.brand}>
            <svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true">
              <path className={styles.markFrame} d="M8 2H28L22 28H2Z" />
              <path fill="#fff" d="M12 9L21 15L12 21Z" />
            </svg>
            <span>AniHub</span>
          </div>

          <div>
            <h1 className={styles.title}>{isRegister ? 'Create your account' : 'Welcome back'}</h1>
            <p className={styles.subtitle}>
              {isRegister ? 'Start tracking what you watch.' : 'Sign in to pick up where you left off.'}
            </p>
          </div>

          <form className={styles.form} onSubmit={handleSubmit} noValidate>
            {notice && (
              <div
                className={notice.tone === 'error' ? styles.error : styles.success}
                role={notice.tone === 'error' ? 'alert' : 'status'}
                aria-live="polite"
              >
                {notice.tone === 'error'
                  ? <CircleAlert size={18} aria-hidden="true" />
                  : <CircleCheck size={18} aria-hidden="true" />}
                <span>{notice.text}</span>
              </div>
            )}

            <div className={styles.field}>
              <label htmlFor="username">Username</label>
              <input
                id="username"
                name="username"
                type="text"
                autoComplete="username"
                autoCapitalize="none"
                spellCheck={false}
                required
                aria-invalid={notice?.tone === 'error' ? true : undefined}
                placeholder="Your username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
            </div>

            {isRegister && (
              <div className={styles.field}>
                <label htmlFor="email">Email</label>
                <input
                  id="email"
                  name="email"
                  type="email"
                  inputMode="email"
                  autoComplete="email"
                  required
                  aria-invalid={notice?.tone === 'error' ? true : undefined}
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>
            )}

            <div className={styles.field}>
              <label htmlFor="password">Password</label>
              <div className={styles.passwordWrap}>
                <input
                  id="password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete={isRegister ? 'new-password' : 'current-password'}
                  required
                  aria-invalid={notice?.tone === 'error' ? true : undefined}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
                <button
                  type="button"
                  className={styles.reveal}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  aria-pressed={showPassword}
                  onClick={() => setShowPassword(!showPassword)}
                >
                  {showPassword ? 'Hide' : 'Show'}
                </button>
              </div>
            </div>

            <button type="submit" className={styles.submit} disabled={loading}>
              {loading && <span className={styles.spinner} aria-hidden="true" />}
              {submitLabel}
            </button>
          </form>

          <p className={styles.switch}>
            {isRegister ? 'Already have an account?' : 'New to AniHub?'}{' '}
            <button type="button" onClick={toggleMode}>
              {isRegister ? 'Sign in' : 'Create an account'}
            </button>
          </p>
        </motion.div>
      </div>

      <footer className={styles.footer}>© 2026 AniHub</footer>
    </div>
  );
}
