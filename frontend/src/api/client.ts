import axiosInstance from '@/lib/axios';

const defaultApiUrl =
  process.env.NODE_ENV === 'production' ? '/api' : 'http://localhost:8000/api';
const apiURL = (process.env.NEXT_PUBLIC_API_URL || defaultApiUrl).trim();
const normalizedApiUrl = apiURL.replace(/\/$/, '');

// Keep relative '/api' -> '' so /uploads/... and SSE URLs remain relative to the current origin.
export const BACKEND_URL =
  normalizedApiUrl === '/api'
    ? ''
    : normalizedApiUrl.replace(/\/api$/, '').replace(/\/$/, '');

export default axiosInstance;
