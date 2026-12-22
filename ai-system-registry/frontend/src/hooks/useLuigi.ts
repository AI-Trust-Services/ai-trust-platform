import { useEffect, useRef } from "react";
import { useLocation, useNavigate, useNavigationType } from "react-router";
import LuigiClient from "@luigi-project/client";

export function useLuigiInit(onInit: (ctx: unknown, restoredPath?: string) => void): void {
  // Capture mfePath from the top-window history entry synchronously — at useEffect
  // registration time, before useTopHistory's mount effect stamps the initial route
  // over it. Luigi's addInitListener callback fires asynchronously (after React's
  // first commit), so reading inside the callback would see the already-overwritten
  // value. Reading here (synchronous, same React commit as useTopHistory's mount
  // effect but registered first because useLuigiInit is called before useTopHistory
  // in App.tsx) captures the original back-button path before it is lost.
  const restoredPathRef = useRef<string | undefined>(
    (window.top?.history.state as { mfePath?: string } | null)?.mfePath ?? undefined,
  );

  useEffect(() => {
    const id = LuigiClient.addInitListener((ctx) => {
      // The restore path was already captured above; drop it from the entry. This is
      // housekeeping only — it does NOT keep a sidebar re-click on the list: a restore
      // (consumeHandoff → navigate replace) re-stamps mfePath right after, on purpose,
      // so a second refresh still restores. The re-click guard is the shell's
      // refreshRoute handler (luigi-config.js, #552).
      // Spread existing state to preserve any keys Luigi/the shell stored on this entry.
      window.top?.history.replaceState(
        { ...(window.top.history.state ?? {}), mfePath: undefined },
        "",
        window.top.location.href,
      );
      onInit(ctx, restoredPathRef.current);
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
  const navigationType = useNavigationType();
  const mounted = useRef(false);
  // Track the location.key of a popstate-driven restore so we can skip
  // re-pushing that navigation to top-window history. Using location.key
  // (set by React Router on every navigate call) avoids the rAF timing
  // race: the key is available synchronously in the same render cycle.
  const restoringKey = useRef<string | null>(null);
  // Path + search (e.g. `?tab=files` on the system detail page) so a back-button
  // or refresh restore reopens the same tab.
  const mfePath = location.pathname + location.search;

  // Sync current MFE path into top-window history on every navigation.
  useEffect(() => {
    if (restoringKey.current === location.key) {
      restoringKey.current = null; // consume the guard
      return; // skip re-syncing the entry we just restored from popstate
    }
    if (!mounted.current) {
      mounted.current = true;
      // On initial mount, stamp mfePath onto the current top-window entry (the Luigi
      // node entry, or the page's own entry when loaded directly). This records the
      // initial route so pressing back from the first detail page returns to the list.
      window.top?.history.replaceState(
        { ...(window.top.history.state ?? {}), mfePath },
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
    //
    // For replace navigations (e.g. consumeHandoff restoring a saved path) we also
    // use replaceState on window.top — a push would create an extra back-step.
    if (window.top !== window) {
      if (navigationType === "REPLACE") {
        window.top?.history.replaceState(
          { ...(window.top.history.state ?? {}), mfePath },
          "",
          window.top.location.href,
        );
      } else {
        window.top?.history.pushState(
          { mfePath },
          "",
          window.top.location.href,
        );
      }
    } else {
      window.history.replaceState(
        { ...window.history.state, mfePath },
        "",
        window.location.href,
      );
    }
  }, [location.key, mfePath, navigationType]);

  // Listen for top-window back/forward and restore the MFE route.
  useEffect(() => {
    const top = window.top ?? window;
    function onPopState(e: PopStateEvent) {
      const path = (e.state as { mfePath?: string } | null)?.mfePath;
      if (!path) return; // no mfePath → Luigi entry, let Luigi handle it
      // navigate() will produce a new location.key; capture it via a
      // synchronous navigate call so the location effect can skip the push.
      // We set restoringKey before navigate() — React Router processes it
      // synchronously and the effect fires with the new key in the same cycle.
      navigate(path, { replace: true });
      // After navigate the new location is committed; read back the key
      // from the router's current state. We use a ref write here (not state)
      // so it is available synchronously when the useEffect above runs.
      // The key is set via the callback form to avoid a stale-closure issue.
      restoringKey.current = window.history.state?.key ?? null;
    }
    top.addEventListener("popstate", onPopState);
    return () => top.removeEventListener("popstate", onPopState);
  }, [navigate]);
}
