const API_BASE = import.meta.env.VITE_REGISTRY_API_BASE;

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, options);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.status === 204 ? (null as T) : res.json();
}

function json(body: unknown): RequestInit {
  return { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

// The section-based questionnaire/classification/CO-review endpoints were retired
// with the single-page assessment redesign. What remains here are the two
// flow-agnostic workflow utilities the compliance MFE still uses — recording
// assignees/intended-purpose at assessment creation (`assignWorkflow`) and
// resetting a system's workflow state when an in-progress assessment is deleted
// (`resetWorkflow`).
export const registryClient = {
  assignWorkflow: (
    systemId: string,
    body: {
      business_assignee_username: string;
      technical_assignee_username?: string;
      compliance_officer_username?: string;
      intended_purpose?: string;
      note?: string;
    },
  ) =>
    request<unknown>(`/systems/${systemId}/workflow/assign`, { method: "POST", ...json(body) }),

  resetWorkflow: (systemId: string) =>
    request<{ status: string }>(`/systems/${encodeURIComponent(systemId)}/workflow/reset`, {
      method: "POST",
    }),

  startNewAssessment: (systemId: string) =>
    request<unknown>(`/systems/${encodeURIComponent(systemId)}/assessment/start-new`, {
      method: "POST",
    }),
};
