import { useAuth } from '@/hooks/useAuth';
import { apiCall } from '@/services/api';
import { formatDate, deepClone } from '../utils';
import { UserModel } from '@/models/user';
import React from 'react';
export function Dashboard(): JSX.Element { const u = useAuth(); return <div>{formatDate(new Date())}</div>; }
export const DeadComponent = () => <span/>;
