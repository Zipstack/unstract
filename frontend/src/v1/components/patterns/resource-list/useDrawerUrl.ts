import { useCallback, useLayoutEffect, useRef } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";

/** The history state key marking a drawer entry this list pushed. */
const DRAWER_STATE = "resourceListDrawer";

export type DrawerUrl = Readonly<{
  /** The open drawer's row id, or null. */
  openId: string | null;
  open: (id: string) => void;
  close: () => void;
  /**
   * Closes the drawer if it still shows `id`, as the URL stands now: for a
   * close asked after an await, when Back may have closed it already.
   */
  closeIfOpen: (id: string) => void;
}>;

/**
 * The detail drawer's row id in the URL (`?<param>=<id>`), beside the list's
 * own parameters. Open pushes an entry marked as this list's, so Back closes
 * the drawer. Close goes back over that entry; a drawer that arrived by link
 * has no entry of ours, so its id is replaced away instead.
 */
export function useDrawerUrl(param: string, enabled: boolean): DrawerUrl {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const openId = enabled ? params.get(param) : null;
  const pushedId = (location.state as Record<string, unknown> | null)?.[
    DRAWER_STATE
  ];

  const open = useCallback(
    (id: string) => {
      // A second click before the drawer covers the row would push a second
      // entry, and Close would go back to the first, still open.
      if (id === openId) {
        return;
      }
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set(param, id);
          return next;
        },
        { state: { [DRAWER_STATE]: id } },
      );
    },
    [param, setParams, openId],
  );

  const close = useCallback(() => {
    if (pushedId !== undefined && pushedId === openId) {
      navigate(-1);
      return;
    }
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete(param);
        return next;
      },
      { replace: true },
    );
  }, [param, setParams, navigate, pushedId, openId]);

  const latest = useRef({ openId, close });
  useLayoutEffect(() => {
    latest.current = { openId, close };
  });
  const closeIfOpen = useCallback((id: string) => {
    if (latest.current.openId === id) {
      latest.current.close();
    }
  }, []);

  return { openId, open, close, closeIfOpen };
}
