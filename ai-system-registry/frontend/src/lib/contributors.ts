import type { DirectoryUser } from "../types";

/**
 * Contributor eligibility, decided by permission — never by role name (#387):
 * a contributor must be able to edit the assessment (`systems:write`) and must
 * not be an approver (`systems:approve`, separation of duties — approvers issue
 * the classification). The backend enforces the approver half
 * (`_assert_valid_contributors`).
 */
export function isEligibleContributor(u: Pick<DirectoryUser, "permissions">): boolean {
  return u.permissions.includes("systems:write") && !u.permissions.includes("systems:approve");
}
