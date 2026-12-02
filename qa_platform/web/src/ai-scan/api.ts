import { apiRequest } from '../api/client';
import type { AiScanMenu, AiScanTreeData } from './types';

export function getAiScanTree() {
  return apiRequest<AiScanTreeData>('/api/ai-scan/tree');
}

export function getAiScanMenu(path: string) {
  return apiRequest<AiScanMenu>(
    `/api/ai-scan/menu?path=${encodeURIComponent(path)}`,
  );
}
