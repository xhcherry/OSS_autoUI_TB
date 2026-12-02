import type { ApiResp } from '../types';

const DEFAULT_TIMEOUT = 30000;

interface RequestOptions {
  method?: string;
  body?: unknown;
  timeout?: number;
}

/** 统一 Fetch 封装：超时控制、JSON 序列化、错误透传 */
export async function apiRequest<T = unknown>(url: string, options: RequestOptions = {}): Promise<ApiResp<T>> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeout ?? DEFAULT_TIMEOUT);

  try {
    const response = await fetch(url, {
      method: options.method ?? 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: options.body != null ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
    const data = (await response.json()) as ApiResp<T>;
    if (!response.ok) {
      throw new Error(data.msg || `HTTP ${response.status}`);
    }
    return data;
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') {
      throw new Error('请求超时，请检查网络连接');
    }
    throw error;
  } finally {
    clearTimeout(timer);
  }
}
