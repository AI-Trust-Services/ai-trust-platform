/** Read a required build-time env var; throw if missing so misconfiguration fails loudly. */
function requireEnv(key: keyof ImportMetaEnv): string {
  const value = import.meta.env[key];
  if (!value) throw new Error(`Missing required environment variable: ${key}`);
  return value;
}

const API_BASE = requireEnv("VITE_OVERVIEW_API_BASE");
export const HEALTH_URL = API_BASE.replace("/v1", "") + "/health";
export const REGISTRY_URL = requireEnv("VITE_REGISTRY_URL");
const USERS_API_BASE = requireEnv("VITE_USERS_API_BASE");
const REGISTRY_API_BASE = requireEnv("VITE_REGISTRY_API_BASE");
const COMPLIANCE_API_BASE = requireEnv("VITE_COMPLIANCE_API_BASE");

// Assessments are fetched only for the systems a view displays. Ids are sent in
// chunks so the query string stays far below proxy URL-length limits, and each
// chunk is paged with limit/offset so no assessment is ever cut off (#389).
const SYSTEM_IDS_PER_REQUEST = 25;
const ASSESSMENTS_PAGE_SIZE = 100;

async function request<T>(path: string, base: string = API_BASE): Promise<T> {
  const res = await fetch(`${base}${path}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export interface MeResponse {
  username: string;
  firstName: string;
  lastName: string;
  email: string;
  roles: string[];
}

export interface OrganizationContact {
  username: string;
  firstName: string;
  lastName: string;
  email: string;
}

export interface OrganizationContactsResponse {
  compliance_officer: OrganizationContact | null;
  organization_admin: OrganizationContact | null;
}

export interface OpenTaskRow {
  source: "assigned" | "review";
  system_id: string;
  system_name: string;
  system_version: string;
  section: string;
  workflow_status: string | null;
  question_key: string;
  question_label: string;
  assigned_at: string;
  assigned_by_username: string | null;
  owner_username: string | null;
  assignment_id?: string | null;
  // Only populated when source === "review" (CO landing: Ready for review).
  tier?: string | null;
  is_chatbot?: boolean | null;
  generates_synthetic_content?: boolean | null;
  co_issued_transparency?: boolean | null;
  planned_rollout_date?: string | null;
}

export interface RecentSystemRow {
  id: string;
  name: string;
  version: string;
  tier: string;
  workflow_status: string;
  is_chatbot: boolean;
  generates_synthetic_content: boolean;
  co_issued_transparency: boolean;
  created_at: string | null;
}

export interface MySystemRow {
  id: string;
  name: string;
  tier: string;
  org_role: string;
  workflow_status: string;
  is_chatbot: boolean;
  generates_synthetic_content: boolean;
  co_issued_transparency: boolean;
  business_owners: string | null;
  contributors: string[];
  assignee_username: string | null;
  business_assignee_username: string | null;
  technical_assignee_username: string | null;
  compliance_officer_username: string | null;
  updated_at: string | null;
  created_at: string | null;
}

export interface AssessmentSummary {
  id: string;
  ai_system_id: string;
  status: string;
  framework_id: string | null;
  created_at: string;
  updated_at: string | null;
}

export interface UserSummary {
  username: string;
  firstName: string;
  lastName: string;
}

const USER_ROLES = [
  "platform_administrator",
  "ai_engineer",
  "ai_compliance_officer",
  "business_owner",
  "auditor",
  "executive",
];

export const api = {
  myPermissions: () =>
    request<{ permissions: string[] }>("/me/permissions", USERS_API_BASE),
  me: () => request<MeResponse>("/me", USERS_API_BASE),
  organizationContacts: () =>
    request<OrganizationContactsResponse>("/me/organization-contacts", USERS_API_BASE),
  myOpenTasks: () => request<OpenTaskRow[]>("/me/open-tasks", REGISTRY_API_BASE),
  mySystems: () => request<MySystemRow[]>("/me/systems", REGISTRY_API_BASE),
  recentSystems: (limit = 5) =>
    request<RecentSystemRow[]>(`/recent-systems?limit=${limit}`, API_BASE),
  // Every assessment of the given AI systems (compliance backend).
  assessmentsForSystems: async (
    systemIds: string[],
  ): Promise<AssessmentSummary[]> => {
    const ids = [...new Set(systemIds)];
    const chunks: string[][] = [];
    for (let i = 0; i < ids.length; i += SYSTEM_IDS_PER_REQUEST) {
      chunks.push(ids.slice(i, i + SYSTEM_IDS_PER_REQUEST));
    }
    const perChunk = await Promise.all(
      chunks.map(async (chunk) => {
        const rows: AssessmentSummary[] = [];
        for (let offset = 0; ; offset += ASSESSMENTS_PAGE_SIZE) {
          const params = new URLSearchParams({
            limit: String(ASSESSMENTS_PAGE_SIZE),
            offset: String(offset),
          });
          for (const id of chunk) params.append("ai_system_id", id);
          const page = await request<AssessmentSummary[]>(
            `/assessments?${params}`,
            COMPLIANCE_API_BASE,
          );
          rows.push(...page);
          if (page.length < ASSESSMENTS_PAGE_SIZE) break;
        }
        return rows;
      }),
    );
    return perChunk.flat();
  },
  allUsers: async (): Promise<UserSummary[]> => {
    const lists = await Promise.all(
      USER_ROLES.map((role) =>
        request<UserSummary[]>(
          `/users/by-role?role=${encodeURIComponent(role)}`,
          USERS_API_BASE,
        ).catch(() => [] as UserSummary[]),
      ),
    );
    const seen = new Set<string>();
    return lists.flat().filter((u) => {
      if (seen.has(u.username)) return false;
      seen.add(u.username);
      return true;
    });
  },
};
