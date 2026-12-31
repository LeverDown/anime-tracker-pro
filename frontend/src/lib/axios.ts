import axios from 'axios';
import * as Sentry from "@sentry/nextjs";

const isServer = typeof window === 'undefined';
const serverProxyUrl = process.env.BACKEND_PROXY_TARGET
  ? `${process.env.BACKEND_PROXY_TARGET.replace(/\/api\/?$/, '').replace(/\/$/, '')}/api`
  : '';
const defaultBrowserApiUrl =
  process.env.NODE_ENV === 'production' ? '/api' : 'http://localhost:8000/api';
const baseURL = isServer
  ? (process.env.INTERNAL_API_URL || serverProxyUrl || 'http://backend:8000/api')
  : (process.env.NEXT_PUBLIC_API_URL || defaultBrowserApiUrl);

const axiosInstance = axios.create({
  baseURL,
  timeout: 30000,
  withCredentials: true,
});

interface QueuedPromise {
  resolve: (value?: unknown) => void;
  reject: (reason?: unknown) => void;
}

let isRefreshing = false;
let failedQueue: QueuedPromise[] = [];

const processQueue = (error: unknown, token: string | null = null) => {
  failedQueue.forEach(prom => {
    if (error) {
      prom.reject(error);
    } else {
      prom.resolve(token);
    }
  });
  failedQueue = [];
};

// Request interceptor for auth token (No manual reading from localStorage per rules, we rely on cookies but if required to set Bearer we'd do it here. Prompt says "does NOT manually read or attach the JWT token. For cookie-based auth, withCredentials: true is the only required config. Verify this is set.")
axiosInstance.interceptors.request.use(
  (config) => {
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

export const isPublicPathname = (pathname: string): boolean => {
  if (pathname === '/' || pathname.startsWith('/register')) return true;
  const publicPrefixes = ['/profile/', '/discover', '/top', '/seasonal', '/schedule', '/anime/'];
  return publicPrefixes.some(
    (prefix) => pathname === prefix.replace(/\/$/, '') || pathname.startsWith(prefix)
  );
};

// Response interceptor for Sentry logging and token refresh
axiosInstance.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    // Token refresh logic
    if (error.response?.status === 401 && !originalRequest._retry && originalRequest.url !== '/auth/refresh' && originalRequest.url !== '/auth/login' && originalRequest.url !== '/auth/logout') {
      if (isRefreshing) {
        return new Promise(function(resolve, reject) {
          failedQueue.push({ resolve, reject });
        }).then(() => {
          return axiosInstance(originalRequest);
        }).catch(err => {
          return Promise.reject(err);
        });
      }

      originalRequest._retry = true;
      isRefreshing = true;

      return new Promise(function (resolve, reject) {
        // Attempt silent refresh via HttpOnly cookie
        axios.post(`${axiosInstance.defaults.baseURL}/auth/refresh`, {}, { withCredentials: true })
          .then(({ data }) => {
            processQueue(null, data.access_token);
            resolve(axiosInstance(originalRequest));
          })
          .catch((err) => {
            processQueue(err, null);
            const refreshStatus = axios.isAxiosError(err) ? err.response?.status : undefined;
            if ((refreshStatus === 401 || refreshStatus === 403) && typeof window !== 'undefined') {
              localStorage.removeItem('username');
              window.dispatchEvent(new CustomEvent('anihub:auth-expired'));
              if (!isPublicPathname(window.location.pathname)) {
                window.location.href = '/';
              }
            }
            reject(err);
          })
          .finally(() => {
            isRefreshing = false;
          });
      });
    }

    // Only report unexpected server (>=500) or network errors; never report 401 or validation/client 4xx responses or log request payloads
    const statusCode = error.response?.status;
    if (!statusCode || statusCode >= 500) {
      Sentry.withScope((scope) => {
        scope.setTag('http.status_code', statusCode ? String(statusCode) : 'network_error');
        if (error.config?.method) {
          scope.setTag('http.method', String(error.config.method).toUpperCase());
        }
        Sentry.captureException(
          new Error(statusCode ? `API server error (${statusCode})` : 'API network error')
        );
      });
    }
    return Promise.reject(error);
  }
);

export default axiosInstance;
