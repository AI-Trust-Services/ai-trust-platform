import { useState, useEffect, useCallback, createContext, useContext, useRef } from "react";
import { useLocation, useNavigate, Outlet } from "react-router";
import { Loader2 } from "lucide-react";
import LuigiClient from "@luigi-project/client";
import { useLuigiInit, useTopHistory } from "./hooks/useLuigi";
import { useTheme, useBranding } from "@ai-trust/react-hooks";
import { usePermissions } from "./hooks/usePermissions";
import { HEALTH_URL } from "./api/client";
import { Button } from "@ai-trust/ui";
import { cn } from "@/lib/utils";

type ToastFn = (msg: string, isError?: boolean) => void;

interface ModalControls {
  modelCreateOpen: boolean;
  setModelCreateOpen: (open: boolean) => void;
  mayWrite: boolean;
  mayApprove: boolean;
  mayWriteAssessments: boolean;
  username: string;
}

const ToastContext = createContext<ToastFn | null>(null);
export const useToast = () => useContext(ToastContext)!;

/**
 * True only for the FIRST registry load after the shell's top window was
 * reloaded (browser refresh), as opposed to a Luigi side-nav click that merely
 * swaps the iframe src. The registry runs same-origin with the shell, so the
 * top window's navigation timing is readable; a cross-origin/unsupported read
 * falls back to "not a reload" → land on the systems list.
 *
 * One-shot per top document: the navigation entry keeps `type === "reload"`
 * for the whole lifetime of the refreshed shell page, so without the marker
 * every later iframe reload (e.g. re-clicking the active nav node, #552) would
 * also look like a refresh and bounce back to the last detail page.
 */
function consumeShellReload(): boolean {
  try {
    const top = window.top as (Window & { __registryReloadConsumed?: boolean }) | null;
    if (!top || top.__registryReloadConsumed) return false;
    top.__registryReloadConsumed = true;
    const nav = top.performance?.getEntriesByType?.(
      "navigation",
    )?.[0] as PerformanceNavigationTiming | undefined;
    return nav?.type === "reload";
  } catch {
    return false;
  }
}

export const ModalContext = createContext<ModalControls | null>(null);
export const useModalControls = () => useContext(ModalContext)!;

export default function App() {
  const [backendOk, setBackendOk] = useState<boolean | null>(null);
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(null);
  const [modelCreateOpen, setModelCreateOpen] = useState(false);
  const healthTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const { can, username } = usePermissions();
  const mayWrite = can("systems:write");
  const mayApprove = can("systems:approve");
  const mayWriteAssessments = can("assessments:write");
  const noWriteTitle = "Requires permission: systems:write";

  // Consume a cross-MFE/in-session handoff: restore a saved path, redirect into
  // the single-page assessment app when another MFE (e.g. compliance) asks us to
  // open an assessment, or — on a genuine browser refresh — restore the last-open
  // system detail. Idempotent: the flags are removed once read.
  //
  // restoredPath: the mfePath captured from top-window history state by useLuigiInit
  // before it clears the entry. Set when Luigi re-activates this iframe via a back-button
  // navigation so we land on the specific registry page (e.g. an open assessment) rather
  // than falling through to the systems list.
  const consumeHandoff = useCallback((restoredPath?: string) => {
    // Read (and consume) the one-shot refresh marker up front, on every call, so a
    // refresh that lands elsewhere can't leave it armed for a later nav click.
    const firstLoadAfterShellReload = consumeShellReload();
    const savedPath = sessionStorage.getItem("lastSystemPath");
    if (savedPath) {
      sessionStorage.removeItem("lastSystemPath");
      navigate(savedPath, { replace: true });
      return;
    }
    // Cross-MFE handoff: compliance redirects an owner/CO into the single-page
    // assessment app via this localStorage flag (replaces the old questionnaire modal).
    const handoff = localStorage.getItem("registry.openAssessment");
    if (handoff) {
      localStorage.removeItem("registry.openAssessment");
      try {
        const { systemId } = JSON.parse(handoff);
        if (systemId) navigate(`/systems/${systemId}/assessment`, { replace: true });
      } catch {
        /* ignore malformed handoff */
      }
      return;
    }
    // Back-button restore: the user was on a deep registry path (e.g. an open assessment),
    // navigated to another MFE, then pressed back. Luigi re-activates this iframe and
    // useLuigiInit captures the mfePath from the previous top-window history entry.
    // Restore it so the user lands back on the same page they left, not the systems list.
    // Guard: only restore paths deeper than the systems list (not '/' or '/systems')
    // so an ordinary Luigi sidebar click that happens to have stale history state still
    // lands on /systems. A click from another nav node gets a fresh Luigi history entry
    // (no mfePath). Re-clicking the already-active registry node pushes no entry — Luigi
    // posts `refreshRoute` and reloads this iframe — so the shell (luigi-config.js)
    // clears mfePath on refreshRoute; otherwise we'd bounce back to the detail page (#552).
    if (restoredPath && restoredPath !== "/" && restoredPath !== "/systems") {
      navigate(restoredPath, { replace: true });
      return;
    }
    // Browser-refresh restore. Luigi reloads the iframe to /registry/ on BOTH a
    // real page refresh and a side-nav click, and both fire this init — but only
    // a refresh reloads the shell top window. Restore the last-open detail page
    // only on the first load after a genuine refresh, so a nav-menu click lands
    // on the list, not the old detail.
    const restorePath = sessionStorage.getItem("registryRestorePath");
    if (restorePath && firstLoadAfterShellReload) {
      navigate(restorePath, { replace: true });
    }
  }, [navigate]);

  // Fires on a FRESH registry iframe load.
  useLuigiInit((_ctx, restoredPath) => consumeHandoff(restoredPath));
  useTopHistory();

  // Luigi caches MFE iframes: when it re-reveals an already-loaded registry
  // iframe (the compliance→registry CO handoff is the common case), addInitListener
  // does NOT re-fire, so the handoff flag would sit unconsumed and the user would
  // land on the systems list. Also consume it on every context update — mirrors
  // what compliance's AssessmentsPage already does for its own handoffs.
  useEffect(() => {
    const id = LuigiClient.addContextUpdateListener(() => consumeHandoff());
    return () => { LuigiClient.removeContextUpdateListener(id); };
  }, [consumeHandoff]);
  useTheme();
  useBranding();

  const checkHealth = useCallback(async () => {
    if (healthTimer.current) clearTimeout(healthTimer.current);
    try {
      const res = await fetch(HEALTH_URL, { cache: "no-store" });
      if (!res.ok) throw new Error();
      setBackendOk(true);
    } catch {
      setBackendOk(false);
      healthTimer.current = setTimeout(checkHealth, 5000);
    }
  }, []);

  useEffect(() => {
    checkHealth();
    return () => { if (healthTimer.current) clearTimeout(healthTimer.current); };
  }, [checkHealth]);

  const showToast = useCallback<ToastFn>((msg, isError = false) => {
    setToast({ msg, isError });
    setTimeout(() => setToast(null), 3500);
  }, []);

  const activeView = location.pathname.startsWith("/models") ? "models" : "systems";
  // Don't show the shell header when viewing a single system or the full-height
  // assessment app — those render their own header.
  const isSystemDetail = /^\/systems\/(?!new$)[^/]+$/.test(location.pathname);
  const isAssessment = /^\/systems\/[^/]+\/assessment(\/|$)/.test(location.pathname);
  const hideHeader = isSystemDetail || isAssessment;

  return (
    <ToastContext.Provider value={showToast}>
      <ModalContext.Provider value={{ modelCreateOpen, setModelCreateOpen, mayWrite, mayApprove, mayWriteAssessments, username }}>
        <div className="flex h-screen flex-col overflow-hidden">
        {!hideHeader && (
        <div className="flex h-14 shrink-0 items-center justify-between border-b border-border bg-card px-6 shadow-[var(--shadow-xs)]">
          <div className="flex items-center gap-3">
            <h1 className="text-lg font-semibold">{activeView === "models" ? "Model Catalog" : "AI System Registry"}</h1>
          </div>
          <div>
            {activeView === "systems" ? (
              <Button disabled={!mayWrite}
                className="border-transparent bg-[#1147E9] text-white hover:bg-[#0d39c4]"
                title={mayWrite ? undefined : "Requires permission: systems:write"}
                onClick={() => navigate("/systems/new")}>
                + Register new AI System
              </Button>
            ) : (
              <Button disabled={!mayWrite} title={mayWrite ? undefined : noWriteTitle}
                onClick={() => setModelCreateOpen(true)}>
                + Add Model
              </Button>
            )}
          </div>
        </div>
        )}

        {backendOk === false && (
          <div className="flex items-center gap-3 border-b border-[var(--danger-border)] bg-[var(--danger-bg)] px-6 py-2.5 text-[13px] text-[var(--danger-fg)]">
            <Loader2 className="size-3.5 animate-spin" />
            <span>Backend is unavailable. Retrying in 5 s…</span>
            <a className="cursor-pointer font-semibold underline" onClick={checkHealth}>Retry now</a>
          </div>
        )}

        <div className="flex-1 min-h-0 overflow-auto">
          <Outlet />
        </div>

        {toast && (
          <div className={cn(
            "fixed bottom-6 right-6 z-[2000] rounded-md px-5 py-3 text-sm text-white shadow-[var(--shadow-md)]",
            toast.isError ? "bg-[var(--danger)]" : "bg-[var(--success)]",
          )}>
            {toast.msg}
          </div>
        )}
        </div>
      </ModalContext.Provider>
    </ToastContext.Provider>
  );
}
