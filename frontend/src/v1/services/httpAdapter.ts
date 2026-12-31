import type { AxiosAdapter } from "axios";

// Apart from http.ts, so `@v1` can export it without loading the client.

export type HttpAdapterWrap = (next: AxiosAdapter) => AxiosAdapter;

let wrapAdapter: HttpAdapterWrap | null = null;

/**
 * Sends every v1 request through `wrap`, for a cloud plugin whose backend
 * needs a step before its calls (a sign-in of its own). `wrap` gets the
 * client's adapter; the client's own headers and errors still apply.
 */
export function wrapHttpAdapter(wrap: HttpAdapterWrap | null): void {
  wrapAdapter = wrap;
}

export const wrappedAdapter = (next: AxiosAdapter): AxiosAdapter =>
  wrapAdapter ? wrapAdapter(next) : next;
