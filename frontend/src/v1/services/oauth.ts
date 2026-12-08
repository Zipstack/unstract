import type { RequestOptions } from "./http";
import { http } from "./http";

/*
 * The connector OAuth sign-in, as v0 runs it. The backend's social-auth
 * routes sit outside the organisation, without a trailing slash.
 */

/** `GET /api/v1/oauth/cache-key/<backend>`: a key the sign-in stores its tokens under. */
export async function getOAuthCacheKey(
  backend: string,
  { signal }: Pick<RequestOptions, "signal"> = {},
): Promise<string> {
  const { data } = await http.get<{ cache_key?: unknown }>(
    `/api/v1/oauth/cache-key/${encodeURIComponent(backend)}`,
    { signal },
  );
  if (typeof data?.cache_key !== "string" || data.cache_key === "") {
    throw new TypeError("OAuth cache-key reply carried no key");
  }
  return data.cache_key;
}

/**
 * The page a popup opens to sign in with `backend`. The provider sends it on
 * to v0's `/oauth-status` page, which reports the outcome through
 * localStorage (see `oauthStatusKey`).
 */
export function oauthLoginUrl(backend: string, cacheKey: string): string {
  return `/api/v1/oauth/login/${encodeURIComponent(backend)}?oauth-key=${encodeURIComponent(cacheKey)}`;
}
