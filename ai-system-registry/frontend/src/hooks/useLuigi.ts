import { useEffect, useRef } from "react";
import { useLocation, useNavigate } from "react-router";
import LuigiClient from "@luigi-project/client";

export function useLuigiInit(onInit: (ctx: unknown) => void): void {
  useEffect(() => {
    const id = LuigiClient.addInitListener((ctx) => {
      // Clear any stale mfePath state from a prior visit so a sidebar click always
      // lands on the systems list rather than a remembered detail page.
      window.top?.history.replaceState({}, "", window.top.location.href);
      onInit(ctx);
      LuigiClient.uxManager().hideLoadingIndicator();
    });
    return () => { LuigiClient.removeInitListener(id); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
}

/**
 * Syncs React Router location changes into the top-window history so the
 * browser back button steps through in-MFE pages rather than jumping straight
 * to the previous Luigi node (the shell landing page).
 *
 * All MFEs run same-origin inside a Luigi iframe, so window.top.history is
 * always accessible. Each in-MFE navigation pushes a new top-window entry
 * with the same shell URL but a {mfePath} state payload. Pressing back fires
 * top-window popstate; if mfePath is present we restore the route inside
 * React Router. When the user exhausts in-MFE history the entry without
 * mfePath is reached and Luigi handles the navigation normally.
 */
export function useTopHistory(): void {
  const location = useLocation();
  const navigate = useNavigate();
  const mounted = useRef(false);
  const restoring = useRef(false);

  // Sync current MFE path into top-window history on every navigation.
  useEffect(() => {
    if (restoring.current) return; // avoid re-syncing during a popstate restore
    if (!mounted.current) {
      mounted.current = true;
      // On initial mount, stamp mfePath onto the current top-window entry (the Luigi
      // node entry, or the page's own entry when loaded directly). This records the
      // initial route so pressing back from the first detail page returns to the list.
      window.top?.history.replaceState(
        { ...(window.top.history.state ?? {}), mfePath: location.pathname },
        "",
        window.top.location.href,
      );
      return;
    }
    // Inside a Luigi iframe window.top !== window, so React Router hash navigation
    // only affects the iframe's history — a pushState on window.top creates one new
    // top-window entry per MFE sub-page, which is what we want.
    // When loaded directly (window === window.top) React Router already pushed a
    // top-window entry for the hash change; we stamp mfePath onto it via replaceState
    // to avoid creating a duplicate entry.
    if (window.top !== window) {
      window.top?.history.pushState(
        { mfePath: location.pathname },
        "",
        window.top.location.href,
      );
    } else {
      window.history.replaceState(
        { ...window.history.state, mfePath: location.pathname },
        "",
        window.location.href,
      );
    }
  }, [location.pathname]);

  // Listen for top-window back/forward and restore the MFE route.
  useEffect(() => {
    const top = window.top ?? window;
    function onPopState(e: PopStateEvent) {
      const path = (e.state as { mfePath?: string } | null)?.mfePath;
      if (!path) return; // no mfePath → Luigi entry, let Luigi handle it
      restoring.current = true;
      navigate(path, { replace: true });
      requestAnimationFrame(() => { restoring.current = false; });
    }
    top.addEventListener("popstate", onPopState);
    return () => top.removeEventListener("popstate", onPopState);
  }, [navigate]);
}
