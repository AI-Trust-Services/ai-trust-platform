// @ai-trust/ui — shared UI box barrel.
//
// Tokens-first step (issue #535): only the design-token layer ships today, as
// `./tokens.css` (imported directly, not through this barrel). The 22 shadcn
// primitives, the `cn` helper and the layout wrappers (<Page>/<PageHeader>/
// <PageContent>) move in here in later steps — re-export them from this file
// as they land. See docs/shared-ui-components.md §7–8.
export {};
