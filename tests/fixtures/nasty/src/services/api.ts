import { getToken } from './auth';
import axios from 'axios';
export function apiCall(url: string) { return axios.get(url, { headers: { auth: getToken() } }); }
