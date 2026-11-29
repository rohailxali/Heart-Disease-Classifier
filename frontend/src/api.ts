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
      ...options,
      signal: controller.signal,
    });
    return response;
  } catch (err: unknown) {
    if (err instanceof Error && err.name === 'AbortError') {
      throw new ApiError(`Request timed out after ${timeoutMs / 1000}s`, 408);
    }
    const target = API_BASE || 'local proxy (/api -> 127.0.0.1:8000)';
    throw new ApiError(`Cannot reach API at ${target} (server offline or CORS blocked).`);
  } finally {
    clearTimeout(timeoutId);
  }
}

async function parseJsonResponse<T>(res: Response, endpoint: string): Promise<T> {
  const contentType = res.headers.get('content-type') || '';

  if (contentType.includes('text/html')) {
    if (!API_BASE) {
      throw new ApiError(
        `API not configured: ${endpoint} returned HTML instead of JSON. On Vercel, set VITE_API_BASE on the frontend project and redeploy; locally, start FastAPI on port 8000.`,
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
    throw new ApiError(
      errorData.detail || `Request to ${endpoint} failed with status ${res.status}`,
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
