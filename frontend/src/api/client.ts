import axiosInstance from '@/lib/axios';

const apiURL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000/api';
export const BACKEND_URL = apiURL.replace(/\/api$/, '').replace(/\/$/, '');

export default axiosInstance;
