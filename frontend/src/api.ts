/**
 * api.ts - Central API client with timeout support, HTML/SSO guard, and configurable base URL.
 */

export const API_BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/+$/, '');

export class ApiError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function isLocalHost(): boolean {
  return (
    typeof window !== 'undefined' &&
    (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
  );
}

/**
 * Fetch wrapper with configurable timeout (defaults to 15 seconds for cold starts).
 */
export async function fetchWithTimeout(
  url: string,
  options: RequestInit = {},
  timeoutMs = 15000,
): Promise<Response> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const fullUrl =
      url.startsWith('http://') || url.startsWith('https://')
        ? url
        : `${API_BASE}${url.startsWith('/') ? '' : '/'}${url}`;

    const response = await fetch(fullUrl, {
      redirect: 'manual',
      ...options,
      signal: controller.signal,
    });
    return response;
  } catch (err: unknown) {
    if (err instanceof Error && err.name === 'AbortError') {
      throw new ApiError(`Request timed out after ${timeoutMs / 1000}s`, 408);
    }
    const target =
      API_BASE ||
      (isLocalHost() ? 'local proxy (/api -> 127.0.0.1:8000)' : 'same-origin /api proxy');
    throw new ApiError(`Cannot reach API at ${target} (server offline or CORS blocked).`);
  } finally {
    clearTimeout(timeoutId);
  }
}

async function parseJsonResponse<T>(res: Response, endpoint: string): Promise<T> {
  if (res.type === 'opaqueredirect' || (res.status >= 300 && res.status < 400)) {
    throw new ApiError(
      isLocalHost()
        ? `API proxy redirected on ${endpoint} (status ${res.status || 302}). Check Vite proxy target http://127.0.0.1:8000.`
        : `API blocked by Vercel Deployment Protection (SSO redirect on ${endpoint}). Disable Vercel Authentication on the API project in Vercel Settings -> Deployment Protection, or point frontend/vercel.json (or VITE_API_BASE) to its unprotected production domain.`,
      res.status || 302,
    );
  }

  const contentType = res.headers.get('content-type') || '';

  if (contentType.includes('text/html')) {
    if (!API_BASE) {
      throw new ApiError(
        `API not configured: ${endpoint} returned HTML instead of JSON. On Vercel, configure frontend/vercel.json rewrite or set VITE_API_BASE and redeploy; locally, run \`npm run dev\`.`,
        res.status,
      );
    }
    throw new ApiError(
      `API at ${API_BASE}${endpoint} returned an HTML page instead of JSON (likely Vercel Deployment Protection / SSO login). Disable Vercel Authentication on the API project or point VITE_API_BASE to its unprotected production domain.`,
      res.status,
    );
  }

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({} as Record<string, string>));
    const localHint =
      isLocalHost() && !API_BASE && res.status >= 502
        ? ' — start FastAPI locally by running `npm run dev` (from repo root or frontend/).'
        : '';
    throw new ApiError(
      (errorData.detail || `Request to ${endpoint} failed with status ${res.status}`) + localHint,
      res.status,
    );
  }

  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiError(`Invalid JSON received from ${endpoint}`, res.status);
  }
}

export interface ApiHealthResponse {
  status: string;
  models_loaded: string[];
  dnn_available: boolean;
  dnn_runtime?: string | null;
  test_samples_count: number;
  seed: number;
  sklearn_version?: string;
}

export async function checkApiHealth(): Promise<ApiHealthResponse> {
  const res = await fetchWithTimeout('/api/health', {}, 15000);
  const data = await parseJsonResponse<ApiHealthResponse>(res, '/api/health');
  if (data.status !== 'healthy') {
    throw new ApiError(`API reported status "${data.status}" instead of "healthy".`);
  }
  return data;
}

export async function fetchApiSchema() {
  const res = await fetchWithTimeout('/api/schema', {}, 15000);
  return parseJsonResponse(res, '/api/schema');
}

export interface PredictionResult {
  ensemble: {
    probability: number;
    prediction: number;
    label: string;
    agreement: string;
    disease_votes: number;
    total_models: number;
    consensus_pct: number;
  };
  models: Record<string, {
    probability: number | null;
    prediction: number | null;
    label: string;
    available: boolean;
  }>;
  input_features: Record<string, unknown>;
  disclaimer: string;
}

export async function fetchApiSamples(n: number = 1): Promise<{ samples: Record<string, unknown>[]; count: number }> {
  const res = await fetchWithTimeout(`/api/samples?n=${n}`, {}, 15000);
  return parseJsonResponse<{ samples: Record<string, unknown>[]; count: number }>(
    res,
    '/api/samples',
  );
}

export async function postPrediction(patientData: Record<string, unknown>): Promise<PredictionResult> {
  const res = await fetchWithTimeout(
    '/api/predict',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patientData),
    },
    20000,
  );
  return parseJsonResponse<PredictionResult>(res, '/api/predict');
}
