import { apiCall } from './api';
export function getToken(): string { return 'tok'; }
export function refreshToken() { return apiCall('/refresh'); }
export function unusedHelper() { return 42; }
