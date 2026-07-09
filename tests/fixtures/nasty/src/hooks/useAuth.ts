import { getToken } from '../services/auth';
export function useAuth() { return { token: getToken() }; }
