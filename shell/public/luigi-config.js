// Re-clicking the already-active side-nav node: Luigi doesn't push a history entry —
// it drops the active iframe and posts {msg:"refreshRoute"} to this window, which
// reloads the MFE at its root viewUrl. The current top-window entry still carries
// the `mfePath` an MFE stamped on it (registry useTopHistory), and the fresh iframe
// would read it as a back-button restore and bounce back to the deep page (#552).
// Clear it so a nav click always lands on the MFE root. Back-button restores are
// unaffected — they arrive via popstate, never refreshRoute. Timing is safe: this
// handler runs as soon as the message is dispatched, long before the new iframe has
// loaded and read history.state.
// Verified against Luigi core 2.31.0 (shell/public/index.html): Luigi posts
// window.postMessage({msg:"refreshRoute"}, "*") on a same-node click, and Luigi's own
// route-change listener filters it with the same `origin === window.origin` check.
// Re-verify the payload when bumping the Luigi version.
window.addEventListener("message", (e) => {
  if (e.origin !== window.origin || e.data?.msg !== "refreshRoute") return;
  if (history.state?.mfePath === undefined) return;
  history.replaceState({ ...history.state, mfePath: undefined }, "", location.href);
});

// Fetch the current user's permissions before building the nav so that each
// nav node is only shown to users who hold at least one of its permissions.
// A page a role has no permission for at all (e.g. Executive → Alerts/Evidence)
// is hidden entirely rather than shown with everything greyed out.
// The check is UX-only; every backend enforces permissions independently.
(async function initShell() {
  let permissions = [];
  let currentUser = { username: "", firstName: "", lastName: "" };
  let platformName = "AI Trust";
  let branding = null;

  // Check if we're in preview mode (draft branding for admin preview)
  // Preview mode uses a separate authenticated endpoint to fetch draft branding
  const urlParams = new URLSearchParams(window.location.search);
  const isPreview = urlParams.get('preview') === 'true';

  try {
    const [permRes, meRes, settingsRes, brandingRes] = await Promise.all([
      fetch("/api/users/v1/me/permissions", { cache: "no-store" }),
      fetch("/api/users/v1/me", { cache: "no-store" }),
      fetch("/api/admin/v1/settings", { cache: "no-store" }),
      // Preview mode fetches draft via authenticated endpoint; normal mode uses public endpoint
      isPreview
        ? fetch("/api/admin/v1/branding?mode=draft", { cache: "no-store" })
        : fetch("/api/admin/v1/branding/public", { cache: "no-store" }),
    ]);
    if (permRes.ok) {
      const data = await permRes.json();
      permissions = data.permissions || [];
    }
    if (meRes.ok) {
      currentUser = await meRes.json();
    }
    if (settingsRes.ok) {
      const s = await settingsRes.json();
      if (s.platform_name) platformName = s.platform_name;
    }
    if (brandingRes.ok) {
      branding = await brandingRes.json();
      // Use org_name from branding if available
      if (branding.org_name) platformName = branding.org_name;
      // Store branding in localStorage for MFEs to pick up
      localStorage.setItem('trust-platform-branding', JSON.stringify(branding));
    }
  } catch (e) {
    permissions = [];
  }

  // pathSegment → permissions that make the node visible (ANY of them suffices).
  const PAGE_PERMISSIONS = {
    "overview": ["systems:read", "systems:write", "assessments:read", "assessments:write", "assessments:approve", "evidence:read", "evidence:write", "evidence:approve", "monitoring:read", "alerts:read", "alerts:handle", "alerts:manage_rules", "audit:read"],
    "dashboard": ["assessments:approve"],
    "task-view": ["systems:read", "systems:write", "assessments:read", "assessments:write", "assessments:approve"],
    "ai-model-registry": ["systems:read", "systems:write"],
    "model-catalog": ["systems:read", "systems:write"],
    // DTA has no dedicated permission — reuse monitoring:read (same audience).
    "decision-trace-analyzer": ["monitoring:read"],
    "monitoring": ["monitoring:read"],
    "alerts": ["alerts:read", "alerts:handle", "alerts:manage_rules"],
    "assessments": ["assessments:read", "assessments:write", "assessments:approve"],
    "obligations": ["assessments:read", "assessments:write", "assessments:approve"],
    "requirements": ["assessments:read", "assessments:write", "assessments:approve"],
    "evidence": ["evidence:read", "evidence:write", "evidence:approve"],
    "users": ["iam:manage"],
    "users-roles": ["iam:manage"],
    "audit": ["audit:read"],
    "admin-home": ["iam:manage"],
    "mail-service": ["iam:manage"],
    "admin-settings": ["iam:manage"],
    "branding": ["iam:manage"],
    "llm-provider": ["iam:manage"],
  };
  const canSee = (seg) =>
    !PAGE_PERMISSIONS[seg] || PAGE_PERMISSIONS[seg].some((p) => permissions.includes(p));

  const base = window.location.origin;
  const children = [
      {
        pathSegment: "overview",
        label: "Overview",
        icon: "home",
        viewUrl: "/overview/",
        navigationContext: "overview",
      },
      {
        pathSegment: "task-view",
        label: "Task View",
        icon: "activities",
        viewUrl: "/overview/#/tasks",
        navigationContext: "task-view",
      },
      {
        pathSegment: "dashboard",
        label: "Organisation overview",
        icon: "pie-chart",
        viewUrl: "/overview/#/dashboard",
        navigationContext: "dashboard",
      },
      {
        pathSegment: "ai-model-registry",
        label: "AI Model Registry",
        icon: "database",
        viewUrl: "/registry/",
        navigationContext: "ai-model-registry",
      },
      {
        pathSegment: "model-catalog",
        label: "Model Catalog",
        icon: "product",
        viewUrl: base + "/registry/#/models",
        navigationContext: "model-catalog",
      },
      // [MVP-off] GenAI-Observability — services not deployed. See root CLAUDE.md "MVP scope".
      /* {
        pathSegment: "decision-trace-analyzer",
        label: "Trace Explorer",
        icon: "detail-view",
        viewUrl: "/dta/",
        navigationContext: "decision-trace-analyzer",
      },
      {
        pathSegment: "monitoring",
        label: "Monitoring",
        icon: "line-chart",
        viewUrl: "/monitoring/",
        navigationContext: "monitoring",
      },
      {
        pathSegment: "alerts",
        label: "Alerts",
        icon: "alert",
        viewUrl: "/alerts/",
        navigationContext: "alerts",
      }, */
      {
        // [hidden] Standalone Assessments page removed from nav — assessments now
        // live under each AI System's view (registry /systems/:id/assessment...).
        // Route kept alive (hideFromNav) so stray deep links don't 404.
        pathSegment: "assessments",
        label: "Assessments",
        icon: "task",
        hideFromNav: true,
        viewUrl: "/compliance/#/assessments",
        navigationContext: "assessments",
      },
      {
        pathSegment: "obligations",
        label: "Obligations",
        icon: "checklist-item",
        viewUrl: "/compliance/#/obligations",
        navigationContext: "obligations",
      },
      {
        pathSegment: "requirements",
        label: "Requirements",
        icon: "shield",
        viewUrl: "/compliance/#/requirements",
        navigationContext: "requirements",
      },
      {
        pathSegment: "evidence",
        label: "Evidence",
        icon: "attachment",
        viewUrl: "/compliance/#/evidence",
        navigationContext: "evidence",
      },
      {
        pathSegment: "admin-home",
        label: "Administration",
        icon: "customer-order-entry",
        viewUrl: "/admin/#/admin-home",
        navigationContext: "admin-home",
        viewGroup: "admin",
      },
      {
        pathSegment: "users",
        label: "Users & Roles",
        icon: "employee",
        viewUrl: "/users/",
        navigationContext: "users",
        viewGroup: "users",
      },
      {
        pathSegment: "users-roles",
        label: "Roles & Permissions",
        hideFromNav: true,
        viewUrl: "/users/#/roles",
        navigationContext: "users-roles",
        viewGroup: "users",
      },
      {
        pathSegment: "audit",
        label: "Audit Trail",
        icon: "activity-2",
        viewUrl: "/audit/",
        navigationContext: "audit",
        viewGroup: "audit",
      },
      {
        pathSegment: "mail-service",
        label: "Mail Service",
        icon: "email",
        viewUrl: "/admin/#/mail-service",
        navigationContext: "mail-service",
        viewGroup: "admin",
      },
      {
        pathSegment: "branding",
        label: "Branding",
        icon: "palette",
        viewUrl: "/admin/#/branding",
        navigationContext: "branding",
        viewGroup: "admin",
      },
      {
        pathSegment: "admin-settings",
        label: "Settings",
        icon: "action-settings",
        viewUrl: "/admin/#/admin-settings",
        navigationContext: "admin-settings",
        viewGroup: "admin",
      },
      {
        pathSegment: "llm-provider",
        label: "LLM Provider",
        icon: "machine",
        viewUrl: "/admin/#/llm-provider",
        navigationContext: "llm-provider",
        viewGroup: "admin",
      },
  ].filter((node) => canSee(node.pathSegment));

  // Always-present hidden fallback node. Appended AFTER the permission filter so it can never be
  // dropped. routing.pageNotFoundHandler (below) redirects any unmapped route here — both genuinely
  // non-existent routes (#466) and deep-links to permission-gated nodes that were filtered out of
  // the tree above (which Luigi also sees as "not found"). Renders the static /not-found.html.
  children.push({
    pathSegment: "not-found",
    label: "Not found",
    hideFromNav: true,
    viewUrl: "/not-found.html",
    // not-found.html loads @luigi-project/client only for its escape-button navigation, so the
    // handshake does eventually fire — but disabling the indicator avoids a spinner flash before
    // the client initialises (and an infinite spinner if the CDN client ever fails to load).
    loadingIndicator: { enabled: false },
  });

  Luigi.setConfig({
  navigation: {
    nodes: [
      {
        pathSegment: "home",
        label: "Home",
        hideFromNav: true,
        // First node the current user can actually see (children is already permission-filtered;
        // the not-found node was pushed last). A static "overview" would dead-end a user who lacks
        // overview's permissions — bare /home would land on the filtered-out node → not-found.
        // The "not-found" guard covers a user who can see nothing at all.
        defaultChildNode: (children[0] && children[0].pathSegment) || "not-found",
        children: children,
      },
    ],
  },

  routing: {
    useHashRouting: true,
    // Any route that doesn't map to a visible nav node lands here instead of Luigi's raw
    // "Could not map exact target node..." error (#466). Covers both non-existent routes and
    // deep-links to permission-gated nodes (filtered out of the tree → "not found" to Luigi).
    // Luigi's navigateTo sets location.hash verbatim, so the target MUST be an absolute path with
    // a leading slash ("/home/not-found") — without it the hash becomes "#home/not-found" and the
    // route never resolves.
    // The registry node was renamed from "ai-system-registry" to "ai-model-registry" (#459);
    // old bookmarks / shared links are redirected to the new node instead of not-found.
    pageNotFoundHandler: (wantedPath) =>
      /^\/?home\/ai-system-registry(\/|$)/.test(wantedPath || "")
        ? { redirectTo: "/home/ai-model-registry" }
        : { redirectTo: "/home/not-found" },
  },

  settings: {
    header: {
      title: platformName,
    },
    responsiveNavigation: "Fiori3",
    sideNavigation: {
      collapsed: true,
    },
    splitView: {
      enabled: false,
    },
    theme: "sap_horizon",
    iframeCreationInterceptor: (iframe) => {
      // Grant clipboard *write* to embedded MFEs — without this, the Permissions
      // Policy on the iframe blocks navigator.clipboard.writeText() (e.g. the
      // registry "Copy ID" button) with a permissions-policy violation.
      // Deliberately NOT granting clipboard-read: no MFE reads the clipboard, and
      // read access would let an MFE silently exfiltrate whatever the user copied.
      iframe.setAttribute("allow", "downloads; clipboard-write");
      iframe.sandbox.add("allow-downloads");
      // Luigi sets iframe.title = "MFE" synchronously after this interceptor returns.
      // One tick deferred so the removal happens after Luigi finishes setting properties.
      setTimeout(() => { iframe.removeAttribute("title"); }, 0);
    },
  },

  lifecycleHooks: {
    luigiAfterInit: () => {
      document.title = platformName;

      // Apply custom favicon if branding has one
      if (branding?.favicon) {
        const link = document.querySelector("link[rel*='icon']") || document.createElement('link');
        link.type = 'image/x-icon';
        link.rel = 'shortcut icon';
        link.href = `/api/admin/v1/branding/public/asset/${branding.favicon}`;
        document.head.appendChild(link);
      }

      // Apply custom branding colors as CSS variables
      // This block runs BEFORE the main styles are added, setting CSS variables
      // that the main styles will reference
      const brandingVars = {};
      const brandingVarsDark = {};
      if (branding) {
        // Brand colors (light mode)
        if (branding.primary_color) {
          brandingVars['--brand-primary'] = branding.primary_color;
          brandingVars['--primary'] = branding.primary_color;
          brandingVars['--brand'] = branding.primary_color;
        }
        if (branding.secondary_color) {
          brandingVars['--secondary'] = branding.secondary_color;
        }
        if (branding.accent_color) {
          brandingVars['--accent'] = branding.accent_color;
        }
        if (branding.warning_color) {
          brandingVars['--warning'] = branding.warning_color;
        }
        // Brand colors (dark mode)
        if (branding.primary_color_dark) {
          brandingVarsDark['--primary'] = branding.primary_color_dark;
          brandingVarsDark['--brand'] = branding.primary_color_dark;
        }
        if (branding.secondary_color_dark) {
          brandingVarsDark['--secondary'] = branding.secondary_color_dark;
        }
        if (branding.accent_color_dark) {
          brandingVarsDark['--accent'] = branding.accent_color_dark;
        }
        if (branding.warning_color_dark) {
          brandingVarsDark['--warning'] = branding.warning_color_dark;
        }
        // Shell colors (light mode)
        if (branding.sidebar_bg) {
          brandingVars['--sidebar-bg'] = branding.sidebar_bg;
        }
        if (branding.sidebar_text) {
          brandingVars['--sidebar-text'] = branding.sidebar_text;
        }
        if (branding.header_bg) {
          brandingVars['--header-bg'] = branding.header_bg;
        }
        if (branding.header_text) {
          brandingVars['--header-text'] = branding.header_text;
        }
        // Shell colors (dark mode)
        if (branding.sidebar_bg_dark) {
          brandingVarsDark['--sidebar-bg'] = branding.sidebar_bg_dark;
        }
        if (branding.sidebar_text_dark) {
          brandingVarsDark['--sidebar-text'] = branding.sidebar_text_dark;
        }
        if (branding.header_bg_dark) {
          brandingVarsDark['--header-bg'] = branding.header_bg_dark;
        }
        if (branding.header_text_dark) {
          brandingVarsDark['--header-text'] = branding.header_text_dark;
        }
        // UI element colors (light mode)
        if (branding.button_bg) {
          brandingVars['--button-bg'] = branding.button_bg;
        }
        if (branding.button_text) {
          brandingVars['--button-text'] = branding.button_text;
        }
        if (branding.table_header_bg) {
          brandingVars['--table-header-bg'] = branding.table_header_bg;
        }
        if (branding.table_border) {
          brandingVars['--table-border'] = branding.table_border;
        }
        if (branding.mfe_bg) {
          brandingVars['--mfe-bg'] = branding.mfe_bg;
        }
        // UI element colors (dark mode)
        if (branding.button_bg_dark) {
          brandingVarsDark['--button-bg'] = branding.button_bg_dark;
        }
        if (branding.button_text_dark) {
          brandingVarsDark['--button-text'] = branding.button_text_dark;
        }
        if (branding.table_header_bg_dark) {
          brandingVarsDark['--table-header-bg'] = branding.table_header_bg_dark;
        }
        if (branding.table_border_dark) {
          brandingVarsDark['--table-border'] = branding.table_border_dark;
        }
        if (branding.mfe_bg_dark) {
          brandingVarsDark['--mfe-bg'] = branding.mfe_bg_dark;
        }
      }

      // Default values (used when branding is not set)
      const sidebarBg = brandingVars['--sidebar-bg'] || '#0f172a';
      const sidebarText = brandingVars['--sidebar-text'] || '#94a3b8';
      const headerBg = brandingVars['--header-bg'] || '#ffffff';
      const headerText = brandingVars['--header-text'] || '#111827';
      const mfeBg = brandingVars['--mfe-bg'] || '#ffffff';
      // Dark mode defaults - use custom dark values or fall back to light values or defaults
      const sidebarBgDark = brandingVarsDark['--sidebar-bg'] || sidebarBg;
      const sidebarTextDark = brandingVarsDark['--sidebar-text'] || sidebarText;
      const headerBgDark = brandingVarsDark['--header-bg'] || '#09090b';
      const headerTextDark = brandingVarsDark['--header-text'] || '#e5e7eb';
      const mfeBgDark = brandingVarsDark['--mfe-bg'] || '#09090b';

      const style = document.createElement("style");
      style.textContent = `:root {
          --luigi-nav-bg: ${sidebarBg};
          --luigi-nav-width: 256px;
          --luigi__shellbar--height: 48px;
          --sidebar-bg: ${sidebarBg};
          --sidebar-text: ${sidebarText};
          --header-bg: ${headerBg};
          --header-text: ${headerText};
          --mfe-bg: ${mfeBg};
        }

        /* ── Shell bar ── */
        .fd-shellbar {
          background: ${headerBg} !important;
          border-bottom: none !important;
          box-shadow: none !important;
          height: 48px !important;
          padding-left: 0 !important;
        }
        .fd-shellbar__title,
        .lui-shellbar__title,
        .shellbar-title {
          color: ${headerText} !important;
          font-family: 'Instrument Sans', -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif !important;
          font-weight: 600 !important;
          font-size: 14px !important;
          letter-spacing: 0 !important;
          line-height: 1 !important;
          display: inline-flex !important;
          align-items: center !important;
          height: auto !important;
          margin: 0 !important;
          padding: 0 !important;
        }
        .fd-shellbar__logo:empty,
        .fd-shellbar__logo--image-replaced {
          display: none !important;
        }
        .fd-shellbar__group--product {
          flex: 0 0 256px !important;
          flex-grow: 0 !important;
          display: flex !important;
          justify-content: flex-start !important;
          overflow: hidden !important;
          padding: 0 0 0 12px !important;
          margin: 0 !important;
        }
        body.semiCollapsed .fd-shellbar__group--product {
          flex: 0 0 48px !important;
          padding: 0 !important;
          justify-content: center !important;
        }
        .fd-shellbar__branding {
          display: inline-flex !important;
          align-items: center !important;
          justify-content: flex-start !important;
          height: 32px !important;
          padding: 0 !important;
          background: transparent !important;
          cursor: pointer !important;
          outline: none !important;
          border-radius: 4px !important;
        }
        .fd-shellbar__branding:hover { background: rgba(255,255,255,0.07) !important; }
        .fd-shellbar__branding:focus { outline: none !important; box-shadow: none !important; }
        .fd-shellbar__branding:focus-visible {
          outline: 2px solid #1147E9 !important;
          outline-offset: 2px !important;
          box-shadow: none !important;
        }

        .fd-shellbar__group--actions,
        .fd-shellbar__actions {
          display: flex !important;
          align-items: center !important;
          gap: 0 !important;
        }
        .lui-burger,
        .fd-shellbar__button.lui-burger,
        button.fd-button--transparent.lui-burger {
          display: none !important;
        }

        /* ── Sidebar ── */
        .fd-app__sidebar,
        .fd-app__split-view,
        .fd-side-nav,
        .lui-side-nav,
        .lui-nav-container,
        .lui-nav,
        .lui-nav__list-wrapper,
        .fd-nested-list,
        .fd-nested-list__group,
        .fd-nested-list__item,
        .fd-navigation__list,
        [class*="side-nav"],
        [class*="lui-nav"],
        nav.fd-navigation {
          background: ${sidebarBg} !important;
          background-color: ${sidebarBg} !important;
          border-right: none !important;
          box-shadow: none !important;
          overflow: hidden !important;
        }
        .fd-app__sidebar {
          border-top-right-radius: 10px !important;
          border-bottom-right-radius: 0 !important;
          margin-top: 0 !important;
          padding-top: 0 !important;
          border-top: none !important;
        }
        .fd-shell__content,
        .fd-shell__body,
        .fd-app__body {
          padding-top: 0 !important;
          margin-top: 0 !important;
        }
        .lui-side-nav--collapsed,
        .lui-side-nav {
          background: ${sidebarBg} !important;
          background-color: ${sidebarBg} !important;
        }
        .fd-app__sidebar,
        .lui-nav-container {
          --fdSideNavBackground: ${sidebarBg} !important;
          --fdShellbarBackground: ${sidebarBg} !important;
          --sapShellColor: ${sidebarBg} !important;
          --sapBaseColor: ${sidebarBg} !important;
          --sapBackgroundColor: ${sidebarBg} !important;
          --sapNeutralBackground: ${sidebarBg} !important;
          --sapContent_ForegroundBackgroundColor: ${sidebarBg} !important;
        }

        /* ── Nav items ── */
        .fd-navigation__list-item a,
        .lui-nav__item a,
        .lui-navigation-list-item a,
        li.fd-navigation__list-item a,
        .fd-nested-list__link {
          color: ${sidebarText} !important;
          font-weight: 400 !important;
          font-size: 13px !important;
          font-family: 'Instrument Sans', -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif !important;
          border-radius: 6px !important;
          margin: 1px 0 !important;
          padding: 7px 12px !important;
          background: transparent !important;
          border: none !important;
          box-shadow: inset 2px 0 0 transparent !important;
          transition: background 0.1s, color 0.1s !important;
          display: flex !important;
          align-items: center !important;
          gap: 10px !important;
        }
        .fd-navigation__list-item a:hover,
        .lui-nav__item a:hover,
        .fd-nested-list__link:hover {
          background: rgba(255,255,255,0.07) !important;
          color: #e2e8f0 !important;
        }
        .fd-navigation__list-item--selected a,
        .lui-nav__item--selected a,
        .is-selected a,
        .lui-navigation-list-item.is-selected a,
        .fd-nested-list__link.is-selected,
        .fd-nested-list__link--current {
          background: rgba(17,71,233,0.18) !important;
          color: #93c5fd !important;
          font-weight: 500 !important;
          box-shadow: inset 2px 0 0 #1147E9 !important;
        }
        .fd-navigation__list-item--selected::before,
        .lui-nav__item--selected::before,
        .is-selected::before {
          display: none !important;
        }
        .fd-navigation__icon,
        .lui-nav__icon,
        .sap-icon,
        .fd-nested-list__icon {
          color: #64748b !important;
          font-size: 15px !important;
        }
        .fd-navigation__list-item a:hover .sap-icon,
        .lui-nav__item a:hover .sap-icon,
        .fd-nested-list__link:hover .sap-icon,
        .fd-nested-list__link:hover .fd-nested-list__icon {
          color: #94a3b8 !important;
        }
        .is-selected .sap-icon,
        .fd-navigation__list-item--selected .sap-icon,
        .fd-nested-list__link.is-selected .sap-icon,
        .fd-nested-list__link--current .sap-icon {
          color: #60a5fa !important;
        }
        .fd-nested-list__title {
          color: inherit !important;
        }
        .fd-nested-list__item,
        .lui-nav__item,
        .fd-navigation__list-item,
        li.fd-navigation__list-item {
          border-bottom: none !important;
          border-top: none !important;
          list-style: none !important;
        }
        .fd-nested-list,
        .fd-navigation__list {
          padding: 0 !important;
          margin: 0 !important;
          border-bottom: none !important;
          border-top: none !important;
        }

        .fd-navigation__list-item a:focus,
        .lui-nav__item a:focus,
        .lui-navigation-list-item a:focus,
        .fd-nested-list__link:focus,
        .fd-nested-list__link:focus-within {
          outline: none !important;
          box-shadow: none !important;
        }
        .fd-navigation__list-item--selected a:focus,
        .lui-nav__item--selected a:focus,
        .is-selected a:focus,
        .fd-nested-list__link.is-selected:focus,
        .fd-nested-list__link--current:focus {
          outline: none !important;
          box-shadow: inset 2px 0 0 #1147E9 !important;
        }

        /* ── Hide Luigi overlay badges (split-view btn, breadcrumbs, view labels) ── */
        .lui-split-view-btn,
        .lui-split-view__start-btn,
        [class*="split-view"][class*="btn"],
        .lui-breadcrumb,
        .fd-breadcrumb,
        .fd-dynamic-page__summarized-title-area,
        [data-testid*="split"],
        .lui-view-group-badge,
        .lui-icon-btn[title*="split" i],
        .fd-shellbar__button[title*="split" i] {
          display: none !important;
        }

        /* ── App / iframe ── */
        html {
          background: ${mfeBg} !important;
        }
        :root {
          --sapBackgroundColor: ${mfeBg};
          --sapShellColor: ${mfeBg};
          --sapBaseColor: ${mfeBg};
          --sapContent_ForegroundBackgroundColor: ${mfeBg};
          --sapPageHeader_Background: ${mfeBg};
        }
        .fd-app__main,
        .fd-app__main-container,
        .fd-shell,
        .fd-shell__content,
        .fd-shell__body,
        [class*="app__main"],
        [class*="main-container"],
        [class*="main-frame"] {
          background: ${mfeBg} !important;
          background-color: ${mfeBg} !important;
          border: none !important;
        }
        body { background: ${mfeBg} !important; }
        .fd-app, .lui-app, #app {
          background: linear-gradient(to right, ${sidebarBg} 256px, ${mfeBg} 256px) !important;
        }
        body.semiCollapsed .fd-app, body.semiCollapsed .lui-app, body.semiCollapsed #app {
          background: linear-gradient(to right, ${sidebarBg} 48px, ${mfeBg} 48px) !important;
        }

        /* ── Dark mode baked into static CSS — active immediately via html.dark ── */
        html.dark {
          background: ${mfeBgDark} !important;
          --sapBackgroundColor: ${mfeBgDark};
          --sapShellColor: ${mfeBgDark};
          --sapBaseColor: ${mfeBgDark};
          --sapContent_ForegroundBackgroundColor: ${mfeBgDark};
          --sapPageHeader_Background: ${mfeBgDark};
        }
        html.dark .fd-shellbar {
          background: ${headerBgDark} !important;
        }
        html.dark .fd-shellbar__title,
        html.dark .lui-shellbar__title,
        html.dark .shellbar-title {
          color: ${headerTextDark} !important;
        }
        html.dark body,
        html.dark .fd-shell, html.dark .fd-shell__content, html.dark .fd-shell__body,
        html.dark .fd-app__main, html.dark .fd-app__main-container,
        html.dark [class*="app__main"], html.dark [class*="main-container"], html.dark [class*="main-frame"],
        html.dark .fd-busy-indicator, html.dark [class*="loading-indicator"], html.dark [class*="busy-indicator"] {
          background: ${mfeBgDark} !important;
          background-color: ${mfeBgDark} !important;
        }
        html.dark .fd-app, html.dark .lui-app, html.dark #app {
          background: linear-gradient(to right, ${sidebarBgDark} 256px, ${mfeBgDark} 256px) !important;
        }
        html.dark body.semiCollapsed .fd-app, html.dark body.semiCollapsed .lui-app, html.dark body.semiCollapsed #app {
          background: linear-gradient(to right, ${sidebarBgDark} 48px, ${mfeBgDark} 48px) !important;
        }
        html.dark .fd-app__sidebar,
        html.dark .fd-app__split-view,
        html.dark .fd-side-nav,
        html.dark .lui-side-nav,
        html.dark .lui-nav-container,
        html.dark .lui-nav,
        html.dark .lui-nav__list-wrapper,
        html.dark .fd-nested-list,
        html.dark .fd-nested-list__group,
        html.dark .fd-nested-list__item,
        html.dark .fd-navigation__list,
        html.dark [class*="side-nav"],
        html.dark [class*="lui-nav"],
        html.dark nav.fd-navigation,
        html.dark .lui-side-nav--collapsed,
        html.dark .lui-side-nav {
          background: ${sidebarBgDark} !important;
          background-color: ${sidebarBgDark} !important;
        }
        html.dark .fd-app__sidebar,
        html.dark .lui-nav-container {
          --fdSideNavBackground: ${sidebarBgDark} !important;
          --fdShellbarBackground: ${sidebarBgDark} !important;
          --sapShellColor: ${sidebarBgDark} !important;
          --sapBaseColor: ${sidebarBgDark} !important;
          --sapBackgroundColor: ${sidebarBgDark} !important;
          --sapNeutralBackground: ${sidebarBgDark} !important;
          --sapContent_ForegroundBackgroundColor: ${sidebarBgDark} !important;
        }

        /* ── Collapsed: icons only, centered ── */
        .lui-side-nav--collapsed .fd-navigation__list-item a,
        .lui-side-nav--collapsed .lui-nav__item a,
        body.semiCollapsed .fd-nested-list__link,
        .lui-side-nav--collapsed .fd-nested-list__link {
          justify-content: center !important;
          padding: 10px !important;
          margin: 2px 0 !important;
        }
        .lui-side-nav--collapsed .fd-navigation__text,
        .lui-side-nav--collapsed .lui-nav__label,
        .lui-side-nav--collapsed span:not(.sap-icon):not(.fd-navigation__icon),
        body.semiCollapsed .fd-nested-list__title,
        .lui-side-nav--collapsed .fd-nested-list__title {
          display: none !important;
        }
        .lui-side-nav--collapsed .sap-icon,
        .lui-side-nav--collapsed .fd-navigation__icon,
        body.semiCollapsed .sap-icon,
        body.semiCollapsed .fd-navigation__icon {
          font-size: 17px !important;
          margin: 0 !important;
        }

        /* ── Brand logo ── */
        .luigi-brand-icon {
          display: inline-flex !important;
          align-items: center !important;
          justify-content: center !important;
          pointer-events: none !important;
        }
        .luigi-brand-icon img {
          pointer-events: none !important;
        }
        .brand-logo-full {
          height: 30px !important;
          display: block !important;
        }
        .brand-logo-full--dark {
          height: 30px !important;
          display: none !important;
        }
        .brand-logo-icon {
          width: 30px !important;
          height: 30px !important;
          display: none !important;
        }
        body.semiCollapsed .brand-logo-full {
          display: none !important;
        }
        body.semiCollapsed .brand-logo-full--dark {
          display: none !important;
        }
        body.semiCollapsed .brand-logo-icon {
          display: block !important;
        }
        html.dark .brand-logo-full {
          display: none !important;
        }
        html.dark .brand-logo-full--dark {
          display: block !important;
        }
        html.dark body.semiCollapsed .brand-logo-full--dark {
          display: none !important;
        }
        html.dark body.semiCollapsed .brand-logo-icon {
          display: block !important;
        }
        .fd-shellbar__title,
        .lui-shellbar__title,
        .shellbar-title {
          display: none !important;
        }

        /* ── Sidebar tooltip ── */
        #luigi-nav-tooltip {
          position: fixed;
          background: #111827;
          color: rgba(255,255,255,0.9);
          padding: 5px 10px;
          border-radius: 4px;
          font-size: 12px;
          font-weight: 500;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
          white-space: nowrap;
          pointer-events: none;
          box-shadow: 0 4px 12px rgba(0,0,0,0.25);
          z-index: 9999;
          display: none;
        }

        /* ── Collapse button ── */
        #luigi-collapse-btn {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-top: auto;
          flex-shrink: 0;
          padding: 10px 16px;
          background: transparent;
          border: none;
          border-top: none;
          color: #64748b;
          font-size: 13px;
          font-weight: 400;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
          cursor: pointer;
          width: 100%;
          box-sizing: border-box;
          text-align: left;
          transition: color 0.1s, background 0.1s;
        }
        #luigi-collapse-btn:hover {
          color: #94a3b8;
          background: rgba(255,255,255,0.07);
        }
        body.semiCollapsed #luigi-collapse-btn {
          justify-content: center;
          padding: 10px;
        }
        body.semiCollapsed #luigi-collapse-btn .collapse-label {
          display: none;
        }
      `;
      document.head.appendChild(style);

      // Remove "MFE" title attribute from any iframes already in the DOM at init time
      // (the first iframe is created before luigiAfterInit fires).
      document.querySelectorAll("iframe[title='MFE']").forEach(f => f.removeAttribute("title"));

      // JS tooltip for collapsed sidebar icons
      const tooltip = document.createElement("div");
      tooltip.id = "luigi-nav-tooltip";
      document.body.appendChild(tooltip);

      function attachTooltips() {
        const links = document.querySelectorAll(".fd-nested-list__link[title]");
        links.forEach(link => {
          if (link.dataset.tooltipBound) return;
          link.dataset.tooltipBound = "1";
          link.addEventListener("mouseenter", () => {
            if (!document.body.classList.contains("semiCollapsed")) return;
            const rect = link.getBoundingClientRect();
            tooltip.textContent = link.getAttribute("title");
            tooltip.style.display = "block";
            tooltip.style.left = (rect.right + 8) + "px";
            tooltip.style.top = (rect.top + rect.height / 2 - tooltip.offsetHeight / 2) + "px";
          });
          link.addEventListener("mouseleave", () => {
            tooltip.style.display = "none";
          });
        });
      }

      // Attach once sidebar is in DOM, re-check on nav changes
      const observer = new MutationObserver(attachTooltips);
      const waitForNav = setInterval(() => {
        const nav = document.querySelector(".fd-nested-list");
        if (nav) {
          clearInterval(waitForNav);
          attachTooltips();
          observer.observe(nav, { childList: true, subtree: true });
        }
      }, 200);

      // Inject brand icon shown in place of the title when collapsed
      const waitForBranding = setInterval(() => {
        const brandingEl = document.querySelector(".fd-shellbar__branding");
        if (!brandingEl) return;
        clearInterval(waitForBranding);
        const icon = document.createElement("span");
        icon.className = "luigi-brand-icon";

        // Use custom branding logos if available, otherwise fall back to defaults
        const logoLightUrl = branding?.logo_horizontal_light
          ? `/api/admin/v1/branding/public/asset/${branding.logo_horizontal_light}`
          : "/brand/svg/horizontal_color.svg";
        const logoDarkUrl = branding?.logo_horizontal_dark
          ? `/api/admin/v1/branding/public/asset/${branding.logo_horizontal_dark}`
          : "/brand/svg/horizontal_color_dark.svg";
        const logoIconUrl = branding?.logo_icon
          ? `/api/admin/v1/branding/public/asset/${branding.logo_icon}`
          : "/brand/svg/Icon_color.svg";

        const imgFull = document.createElement("img");
        imgFull.src = logoLightUrl;
        imgFull.alt = platformName;
        imgFull.className = "brand-logo-full";
        const imgFullDark = document.createElement("img");
        imgFullDark.src = logoDarkUrl;
        imgFullDark.alt = platformName;
        imgFullDark.className = "brand-logo-full--dark";
        const imgIcon = document.createElement("img");
        imgIcon.src = logoIconUrl;
        imgIcon.alt = platformName;
        imgIcon.className = "brand-logo-icon";
        icon.appendChild(imgFull);
        icon.appendChild(imgFullDark);
        icon.appendChild(imgIcon);
        brandingEl.appendChild(icon);
        brandingEl.addEventListener("click", () => {
          window.location.hash = '/home/overview';
        });
      }, 200);

      // Inject collapse button at the bottom of the sidebar
      const waitForCollapse = setInterval(() => {
        if (document.getElementById("luigi-collapse-btn")) { clearInterval(waitForCollapse); return; }
        const sidebar = document.querySelector(".lui-side-nav") ||
                        document.querySelector(".fd-side-nav") ||
                        document.querySelector(".lui-nav-container");
        if (!sidebar) return;
        clearInterval(waitForCollapse);

        // Make sidebar a flex column so margin-top:auto pushes the button down
        sidebar.style.display = "flex";
        sidebar.style.flexDirection = "column";

        const btn = document.createElement("button");
        btn.id = "luigi-collapse-btn";

        const arrow = document.createElement("span");
        const label = document.createElement("span");
        label.className = "collapse-label";
        label.textContent = "Collapse";
        btn.appendChild(arrow);
        btn.appendChild(label);

        function updateState() {
          const collapsed = document.body.classList.contains("semiCollapsed");
          arrow.textContent = collapsed ? "›" : "‹";
        }
        updateState();

        btn.addEventListener("click", () => {
          const burger = document.querySelector(".lui-burger");
          if (burger) burger.click();
        });

        new MutationObserver(updateState).observe(document.body, {
          attributes: true, attributeFilter: ["class"],
        });

        sidebar.appendChild(btn);
      }, 300);

      // Inject alerts bell + account chip into shell bar
      const waitForShellbar = setInterval(() => {
        const shellbar = document.querySelector(".fd-shellbar__group--actions, .fd-shellbar__actions");
        if (shellbar) {
          clearInterval(waitForShellbar);
          // Tenant-aware front-channel logout href. The shell is SHARED across tenants, so we clear BOTH the
          // oauth2-proxy session AND the tenant realm's Keycloak SSO session in the browser — a backchannel
          // logout alone leaves the KEYCLOAK_SESSION cookie alive and the proxy silently re-authenticates on
          // the next request. Derived from the current host at runtime:
          //   per-tenant host = ai-trust-mt-<org>.<suffix>  →  realm = <org>, kc base = https://<suffix>/keycloak
          // For any other host (shared ai-trust-mt.<suffix> or single-tenant deploy) fall back to plain sign_out.
          // This href is used by the account-chip dropdown's "Sign out" link below.
          const signOutHref = (function () {
            let href = "/oauth2/sign_out";
            try {
              const host = window.location.hostname;                 // ai-trust-mt-<org>.<suffix>
              const m = host.match(/^ai-trust-mt-([^.]+)\.(.+)$/);   // [1]=org, [2]=suffix
              if (m) {
                const org = m[1], suffix = m[2];
                const origin = window.location.origin;               // https://ai-trust-mt-<org>.<suffix>
                // Land the browser on /oauth2/start AFTER Keycloak logout, so a logged-out user is taken
                // straight to a fresh login instead of a blank/403 page (luigi-config.js is protected, so
                // the bare origin 403s once the session is gone). /oauth2/start re-initiates OIDC login.
                const postLogout = origin + "/oauth2/start";
                const kcLogout =
                  "https://" + suffix + "/keycloak/realms/" + org +
                  "/protocol/openid-connect/logout" +
                  "?post_logout_redirect_uri=" + encodeURIComponent(postLogout) +
                  "&client_id=aitrust-mt-app";
                href = "/oauth2/sign_out?rd=" + encodeURIComponent(kcLogout);
              }
            } catch (e) { /* fall back to plain sign_out */ }
            return href;
          })();

          const displayName = [currentUser.firstName, currentUser.lastName].filter(Boolean).join(" ") || currentUser.username;
          const initials = currentUser.firstName && currentUser.lastName
            ? (currentUser.firstName[0] + currentUser.lastName[0]).toUpperCase()
            : (currentUser.username || "?").slice(0, 2).toUpperCase();
          const rawRole = (currentUser.roles || [])[0] || "";
          const roleLabel = rawRole.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());

          // ── Alerts bell ── [MVP-off] Alerts is disabled; the bell linked to the
          // removed /home/alerts node. Re-enable together with the Alerts service.
          /* [MVP-off]
          const bell = document.createElement("button");
          bell.id = "luigi-alerts-bell";
          bell.style.cssText = `
            position:relative; display:inline-flex; align-items:center; justify-content:center;
            width:32px; height:36px; background:transparent; border:none;
            border-radius:6px; cursor:pointer; color:#374151; margin-right:12px; margin-top:3px;
            flex-shrink:0; align-self:center;
          `;
          bell.innerHTML = `
            <span class="sap-icon sap-icon--bell" style="font-size:20px; pointer-events:none;"></span>
            <span id="luigi-alerts-count" style="
              display:none; position:absolute; top:1px; right:1px;
              min-width:15px; height:15px; background:#dc2626; color:#fff;
              font-size:9px; font-weight:700; line-height:1; border-radius:8px;
              padding:0 3px; align-items:center; justify-content:center;
            "></span>
          `;
          bell.addEventListener("click", () => { window.location.hash = "#/home/alerts"; });
          bell.addEventListener("mouseenter", () => { bell.style.background = document.documentElement.classList.contains('dark') ? 'rgba(255,255,255,0.07)' : '#f3f4f6'; });
          bell.addEventListener("mouseleave", () => { bell.style.background = "transparent"; });

          async function fetchAlertCount() {
            if (!permissions.includes("alerts:read")) return;
            try {
              const res = await fetch("/api/alerts/v1/count", { cache: "no-store" });
              if (res.ok) {
                const data = await res.json();
                const count = data.count ?? 0;
                const badge = document.getElementById("luigi-alerts-count");
                if (badge) {
                  badge.textContent = count > 99 ? "99+" : String(count);
                  badge.style.display = count > 0 ? "inline-flex" : "none";
                }
              }
            } catch {}
          }
          fetchAlertCount();
          setInterval(fetchAlertCount, 30000);
          */

          // ── User account chip ──
          const wrapper = document.createElement("div");
          wrapper.style.cssText = "position:relative; display:inline-flex; align-items:center; height:36px; align-self:center; margin-right:8px;";

          const trigger = document.createElement("button");
          trigger.style.cssText = `
            display:inline-flex; align-items:center; gap:8px;
            background:transparent; border:1px solid transparent;
            border-radius:8px; padding:2px 8px 2px 2px;
            color:#374151; font-size:13px; font-weight:500;
            font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
            cursor:pointer; height:36px; transition:background 0.15s, border-color 0.15s;
          `;
          trigger.innerHTML = `
            <span style="
              width:28px; height:28px; border-radius:50%;
              background:linear-gradient(135deg, #1147E9 0%, #6C1AF4 100%); display:inline-flex;
              align-items:center; justify-content:center;
              font-size:10px; font-weight:700; flex-shrink:0; color:#ffffff;
              letter-spacing:0.04em;
            ">${initials}</span>
            <span style="display:flex; flex-direction:column; align-items:flex-start; min-width:0;">
              <span style="max-width:120px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; line-height:1.2;">${displayName}</span>
              ${roleLabel ? `<span style="font-size:11px; font-weight:400; color:#9ca3af; max-width:120px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; line-height:1.2;">${roleLabel}</span>` : ""}
            </span>
            <span class="sap-icon sap-icon--slim-arrow-down" style="font-size:10px; color:#9ca3af; margin-left:-2px; flex-shrink:0;"></span>
          `;

          const dropdown = document.createElement("div");
          dropdown.id = 'luigi-account-dropdown';
          dropdown.style.cssText = `
            display:none; position:absolute; top:calc(100% + 8px); right:0;
            background:#ffffff; border:1px solid #e4e4e7; border-radius:10px;
            box-shadow:0 8px 24px rgba(0,0,0,0.10), 0 2px 6px rgba(0,0,0,0.06);
            min-width:200px; z-index:9999; overflow:hidden;
          `;
          dropdown.innerHTML = `
            <div style="padding:12px 14px 10px; display:flex; align-items:center; gap:10px;">
              <span style="
                width:34px; height:34px; border-radius:50%; flex-shrink:0;
                background:linear-gradient(135deg, #1147E9 0%, #6C1AF4 100%); display:inline-flex;
                align-items:center; justify-content:center;
                font-size:12px; font-weight:700; color:#ffffff; letter-spacing:0.04em;
              ">${initials}</span>
              <div style="min-width:0;">
                <div class="lui-name" style="font-size:13px; font-weight:600; color:#111827; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${displayName}</div>
                <div style="font-size:11px; color:#9ca3af; margin-top:1px; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${currentUser.username}</div>
              </div>
            </div>
            <div class="lui-divider" style="height:1px; background:#f3f4f6; margin:0 4px;"></div>
            <div style="padding:4px;">
              <a href="${signOutHref}" style="
                display:flex; align-items:center; gap:8px;
                padding:8px 10px; color:#374151; text-decoration:none;
                font-size:13px; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
                border-radius:6px; transition:background 0.1s;
              "
              onmouseover="this.style.background=document.documentElement.classList.contains('dark')?'rgba(255,255,255,0.07)':'#f4f4f5'"
              onmouseout="this.style.background='transparent'">
                <span class="sap-icon sap-icon--log" style="font-size:14px; color:#9ca3af;"></span>
                Sign out
              </a>
            </div>
          `;

          trigger.addEventListener("click", (e) => {
            e.stopPropagation();
            dropdown.style.display = dropdown.style.display === "none" ? "block" : "none";
          });
          document.addEventListener("click", () => { dropdown.style.display = "none"; });
          trigger.addEventListener("mouseenter", () => { const d = document.documentElement.classList.contains('dark'); trigger.style.background = d ? 'rgba(255,255,255,0.07)' : '#f4f4f5'; trigger.style.borderColor = d ? 'rgba(255,255,255,0.08)' : '#e4e4e7'; });
          trigger.addEventListener("mouseleave", () => { trigger.style.background = "transparent"; trigger.style.borderColor = "transparent"; });

          // ── Dark mode toggle ──
          const THEME_KEY = 'trust-platform-theme';
          const darkToggle = document.createElement('button');
          darkToggle.setAttribute('aria-label', 'Toggle dark mode');
          darkToggle.style.cssText = `
            position:relative; display:inline-flex; align-items:center; justify-content:center;
            width:32px; height:36px; background:transparent; border:none;
            border-radius:6px; cursor:pointer; margin-right:4px; margin-top:3px;
            flex-shrink:0; align-self:center;
          `;

          function applyShellTheme(dark) {
            document.documentElement.classList.toggle('dark', dark);
            let ov = document.getElementById('luigi-dark-overrides');
            // Use configured branding colors, preferring *_dark variants in dark mode
            const navBg = dark
              ? (branding?.sidebar_bg_dark || branding?.sidebar_bg || '#0f172a')
              : (branding?.sidebar_bg || '#0f172a');
            const headerBgColor = dark
              ? (branding?.header_bg_dark || branding?.header_bg || '#09090b')
              : (branding?.header_bg || '#ffffff');
            const mfeBgColor = dark
              ? (branding?.mfe_bg_dark || branding?.mfe_bg || '#09090b')
              : (branding?.mfe_bg || '#ffffff');
            if (dark) {
              if (!ov) { ov = document.createElement('style'); ov.id = 'luigi-dark-overrides'; document.head.appendChild(ov); }
              ov.textContent = `
                .fd-shellbar { background: ${headerBgColor} !important; border-bottom: none !important; }
                html, body { background: ${mfeBgColor} !important; }
                .fd-app, .lui-app, #app {
                  background: linear-gradient(to right, ${navBg} 256px, ${mfeBgColor} 256px) !important;
                }
                body.semiCollapsed .fd-app, body.semiCollapsed .lui-app, body.semiCollapsed #app {
                  background: linear-gradient(to right, ${navBg} 48px, ${mfeBgColor} 48px) !important;
                }
                .fd-shell, .fd-shell__content, .fd-shell__body,
                .fd-app__main, .fd-app__main-container,
                [class*="app__main"], [class*="main-container"], [class*="main-frame"] {
                  background: ${mfeBgColor} !important;
                }
                #luigi-account-dropdown { background: #18181b !important; border-color: rgba(255,255,255,0.08) !important; box-shadow: 0 8px 24px rgba(0,0,0,0.5), 0 2px 6px rgba(0,0,0,0.3) !important; }
                #luigi-account-dropdown .lui-name { color: #f9fafb !important; }
                #luigi-account-dropdown .lui-divider { background: rgba(255,255,255,0.08) !important; }
                #luigi-account-dropdown a { color: #e2e8f0 !important; }
              `;
            } else {
              if (ov) ov.remove();
            }
            const moonSvg = `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;
            const sunSvg = `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`;
            darkToggle.innerHTML = dark ? sunSvg : moonSvg;
            darkToggle.style.color = dark ? '#94a3b8' : '#374151';
            // bell.style.color = dark ? '#94a3b8' : '#374151'; // [MVP-off] Alerts bell disabled
            trigger.style.color = dark ? '#e2e8f0' : '#374151';
          }

          applyShellTheme(localStorage.getItem(THEME_KEY) === 'dark');

          darkToggle.addEventListener('click', () => {
            const nowDark = !document.documentElement.classList.contains('dark');
            // In preview mode, only toggle locally without affecting main UI's localStorage
            if (isPreview) {
              console.log('[Shell] Preview mode - skipping localStorage theme write');
            } else {
              localStorage.setItem(THEME_KEY, nowDark ? 'dark' : 'light');
            }
            applyShellTheme(nowDark);
          });
          darkToggle.addEventListener('mouseenter', () => { darkToggle.style.background = document.documentElement.classList.contains('dark') ? 'rgba(255,255,255,0.07)' : '#f3f4f6'; });
          darkToggle.addEventListener('mouseleave', () => { darkToggle.style.background = 'transparent'; });

          wrapper.appendChild(trigger);
          wrapper.appendChild(dropdown);
          shellbar.prepend(wrapper);
          // shellbar.prepend(bell); // [MVP-off] Alerts bell disabled
          shellbar.prepend(darkToggle);
        }
      }, 200);
    },
  },
  });
})();
