import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';

// Set VITE_API_URL at build time for any deployment. Without it the app talks to a local backend
// only, so a login token is never sent to a server the person running the app did not choose.
const rawBaseUrl = import.meta.env.VITE_API_URL || 'http://localhost:8000';

// Ensure base URL does not have duplicate trailing slashes or duplicate /api/v1
export const API_BASE_URL = rawBaseUrl
  .replace(/\/api\/v1\/?$/, '')
  .replace(/\/$/, '');

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    const token = localStorage.getItem('flowforge_token');
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error: AxiosError) => {
    return Promise.reject(error);
  }
);

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error.response?.status === 401) {
      localStorage.removeItem('flowforge_token');
      localStorage.removeItem('flowforge_refresh_token');
      if (
        !window.location.pathname.includes('/login') &&
        !window.location.pathname.includes('/register')
      ) {
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  }
);
