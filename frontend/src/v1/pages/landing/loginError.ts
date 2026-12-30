/*
 * Why a login came back, by the `code` the backend's error redirect carries.
 * v0's /error page has the same messages. Only text from here is shown: the
 * URL is anyone's to write.
 */

export type LoginError = Readonly<{ title: string; detail: string }>;

const ASK_ADMIN =
  "Contact the admin of your organisation's account to get access.";

const LOGIN_ERRORS: Readonly<Record<string, LoginError>> = {
  IDM: {
    title: "This invitation is not meant for you.",
    detail:
      "Use the email address you were invited with. If that does not work, ask the organisation owner for another invite.",
  },
  INF: {
    title: "This invitation is invalid or has expired.",
    detail: "Ask the organisation owner for another invite.",
  },
  UMM: {
    title: "You seem to be a member of multiple organisations.",
    detail: "This is not normally allowed. Contact support.",
  },
  USF: {
    title: "An account for your organisation already exists.",
    detail: `${ASK_ADMIN} Or sign up with a different email address.`,
  },
  USR: { title: "Sign-up is not allowed.", detail: ASK_ADMIN },
  INE001: {
    title: "This email address is not allowed.",
    detail: "Disposable email addresses are not allowed.",
  },
  INE002: {
    title: "This email address is not valid.",
    detail: "Use a valid email address.",
  },
  INE003: {
    title: "This email address is not allowed.",
    detail: "Use a different email address.",
  },
  INS: {
    title: "Access denied.",
    detail: "Contact your administrator to request access.",
  },
};

const UNKNOWN: LoginError = {
  title: "We could not log you in.",
  detail: "Try again. If it keeps happening, contact support.",
};

/** The parameters that report a failed login; a link to another screen drops them. */
export const LOGIN_ERROR_PARAMS = [
  "code",
  "domain",
  "error",
  "error_description",
] as const;

export function loginError(params: URLSearchParams): LoginError | null {
  const code = params.get("code");
  if (code === null && !params.has("error")) {
    return null;
  }
  return code !== null && Object.hasOwn(LOGIN_ERRORS, code)
    ? LOGIN_ERRORS[code]
    : UNKNOWN;
}
