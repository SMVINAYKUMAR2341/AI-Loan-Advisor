// Portal endpoints already start with a slash, including login and signup.
export const API_BASE_URL = (import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '');

export async function readAuthResponse(response: Response, action: 'Login' | 'Registration') {
    // Nginx can return an HTML error page when the API is unreachable.
    const body = await response.json().catch(() => null);
    if (!response.ok && typeof body?.detail === 'string' && body.detail) {
        throw new Error(body.detail);
    }
    const identifier = action === 'Login' ? body?.access_token : body?.id;
    if (!response.ok || typeof identifier !== 'string' || !identifier.trim()) {
        throw new Error(`${action} failed. Unexpected service response (HTTP ${response.status}). Please try again later.`);
    }
    return body;
}
