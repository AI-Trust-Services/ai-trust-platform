export type TierKey = "prohibited" | "gpai-systemic" | "gpai-standard" | "high" | "limited" | "minimal" | "pending";
export type LifecycleKey = "development" | "testing" | "prod_ready" | "market" | "service" | "updated" | "decommissioned";
export type OrgRole = "pending" | "provider" | "deployer" | "both" | "importer" | "distributor" | "authorised_representative";
export type SystemType = "application" | "model" | "component" | "service";
export type AutonomyLevel = "decision_support" | "human_in_the_loop" | "human_on_the_loop" | "fully_automated";
export type WorkflowStatus = "draft" | "business_pending" | "technical_pending" | "pending_review" | "info_requested" | "approved" | "rejected" | "returned";
export type RegistrationMode = "ai" | "manual_questionnaire" | "full_manual";

// Minimal subset of the compliance AssessmentResponse consumed by the Systems
// table to derive per-system assessment state (Start / Continue / View).
export interface AssessmentRow {
  id: string;
  ai_system_id: string;
  status: string;
}
export type AssessmentAction = "start" | "continue" | "view";

export interface AISystem {
  id: string;
  name: string;
  version: string;
  provider: string;
  org_name: string;
  org_role: OrgRole;
  provider_country: string;
  deployment_country: string | null;
  system_type: SystemType;
  autonomy_level: AutonomyLevel;
  lifecycle: LifecycleKey;
  description: string;
  intended_purpose: string;
  department: string | null;
  use_case: string | null;
  people_affected: string | null;
  decision_context: string | null;
  tier: TierKey;
  basis: string;
  annex_iii_area: number | null;
  compliance: number;
  created_at: string;
  updated_at: string;
  workflow_status: WorkflowStatus;
  registration_mode: RegistrationMode;
  assignee_username: string | null;
  compliance_officer_username: string | null;
  business_assignee_username: string | null;
  technical_assignee_username: string | null;
  // Business answers live at the top level; technical free-text answers (AI mode)
  // are nested under the "technical" key. Values are strings except that nesting.
  questionnaire_answers: Record<string, unknown> | null;
  registration_documents: RegistrationDocument[] | null;
  business_owners: string | null;
  contributors: string[] | null;
  git_repo_url: string | null;
  planned_rollout_date: string | null;
  // Two shapes: legacy bare RationaleItem[] (AI-assisted intake) or the extended
  // ClassificationRationale object (questionnaire workflow, CO-only). Discriminate
  // with Array.isArray().
  classification_rationale: RationaleItem[] | ClassificationRationale | null;
  is_gpai: boolean;
  training_compute_flops: number;
  is_chatbot: boolean;
  generates_synthetic_content: boolean;
  // CO-issued Art. 50 transparency companion to the tier (#348). The single
  // source of truth for the transparency label — set only when a CO issues the
  // classification, reset to false on start-new. Drives TierBadge's companion.
  co_issued_transparency: boolean;
  subliminal_manipulation: boolean;
  exploits_vulnerability: boolean;
  social_scoring_public: boolean;
  real_time_biometric_public: boolean;
  emotion_recognition_workplace: boolean;
  untargeted_facial_scraping: boolean;
  predictive_policing: boolean;
  biometric_categorisation_sensitive: boolean;
  is_biometric_identification: boolean;
  is_critical_infrastructure: boolean;
  is_education_related: boolean;
  is_employment_related: boolean;
  is_credit_scoring: boolean;
  is_public_service: boolean;
  is_law_enforcement: boolean;
  is_migration: boolean;
  is_judicial_admin: boolean;
  field_confirmations: Record<string, boolean> | null;
}

export interface WorkflowStep {
  id: string;
  step: string;
  actor_username: string;
  assignee_username: string | null;
  note: string | null;
  created_at: string;
}

// ── Single-page assessment (issues #346 / #314) ──────────────────────────────

export type ConfidenceLevel = "high" | "medium" | "low";
export type AnswerSource = "ai_prefilled" | "manual";

export interface QuestionState {
  question_key: string;
  answer: string | null;
  answer_source: AnswerSource;
  confidence: ConfidenceLevel | null;
  confirmed: boolean;
  owner_confirmed: boolean;
  assignee_username: string | null;
  comment_count: number;
  has_qualifying_comment: boolean;
  needs_attention: boolean;
  can_edit: boolean;
  ai_references: Array<{
    sourceType?: string;
    source?: string;
    sourceId?: string | null;
    location?: string | null;
    quote?: string | null;
  }>;
  ai_explanation: string | null;
  // The AI's originally-proposed answer, retained even after the owner overrides
  // it (answer_source flips to "manual"); null when the AI did not answer. Confidence
  // and references describe THIS answer, so the reviewer can see both the AI
  // suggestion and the user's answer (#435).
  ai_original_answer: string | null;
  // True while the background prefill pipeline is running and this question
  // has not yet received an AI answer. Clears when the batch covering it completes.
  llm_pending: boolean;
  // True when `answer` is the compliance officer's FINAL override issued at /issue
  // (#498), shown on the owner's read-only "View results" so the questionnaire is
  // consistent with the issued classification. UI labels it "Adjusted by Compliance
  // Officer". Optional — only present on an approved cycle.
  co_overridden?: boolean;
}

export interface ConfidenceCounts {
  high: number;
  medium: number;
  low: number;
}

export interface DecisiveQuestion {
  section: string;
  question_key: string;
  question_label: string;
  answer: string | null;
}

export interface SourceDocumentRef {
  name: string;
  page: number | null;
}

export interface ContributorRef {
  username: string;
  display_name: string | null;
}

export interface AssessmentState {
  system_id: string;
  assessment_id: string;
  system_name: string;
  registration_mode: string;
  owner_username: string | null;
  compliance_officer_username: string | null;
  workflow_status: string;
  status_label: string;
  editable: boolean;
  tier: TierKey;
  basis: string | null;
  org_role: OrgRole | null;
  reasoning: string | null;
  transparency: boolean;
  confidence_counts: ConfidenceCounts;
  attention_count: number;
  decisive_questions: DecisiveQuestion[];
  source_documents: SourceDocumentRef[];
  questions: QuestionState[];
  contributors: ContributorRef[];
  prefilled: boolean;
  // True while the background prefill pipeline is still running.
  prefill_pending: boolean;
  // True if the background pipeline failed — user may retry via /open.
  prefill_failed: boolean;
  // True if the completed prefill ran on the offline stub (no live LLM) — answers
  // are placeholder and the classification is not meaningful; show a contact-admin banner.
  prefill_stub: boolean;
  // #481 — the CO's persisted in-review answer overrides for this cycle
  // ({question_key: [values]}); empty for owner/contributor. Re-seeds the CO's
  // working selection after leaving and returning to the review.
  co_draft_answers: Record<string, string[]>;
  // #481 — the CO's covering comment from /issue (per-cycle); shown in the read-only
  // issued-classification view. null until issued.
  co_issued_note: string | null;
  // #498 — the question_keys the CO has confirmed while reviewing this (locked) cycle.
  // Drives the sidebar Complete/Incomplete in CO review mode + the issue gate; empty
  // for the owner/contributor view.
  co_confirmed_keys: string[];
  // Rule C: {question_key: iso8601} of when the CO changed a previously-confirmed answer
  // (server-derived). A CO comment at/after it satisfies the re-change gate; drives the
  // per-question Confirm-button gate. Empty for the owner/contributor view.
  co_answer_changed_at?: Record<string, string>;
  // #482: the CO's most recent rejection note while the cycle is `returned`.
  // null unless the live cycle was sent back with comments.
  review_note: ReviewNote | null;
}

export interface ReviewNote {
  note: string;
  author: string;
  created_at: string;
}

export interface QuestionComment {
  id: string;
  question_key: string;
  author_username: string;
  body: string;
  created_at: string;
}

export interface AssessmentFileCitation {
  question_key: string;
  question_position: number;
  quote?: string | null;
  location?: string | null;
}

export interface AssessmentFile {
  document_id: string;
  version_id: string;
  filename: string;
  version_label?: string | null;
  indexed_at?: string | null;
  citations: AssessmentFileCitation[];
}

export interface UserSummary {
  username: string;
  firstName: string;
  lastName: string;
}

// ── Model Card (new rich schema) ─────────────────────────────────────────────

export interface Metric {
  id: string;
  value: number;
  name: string;
  dataset: string | null;
  config: string | null;
  args: Record<string, unknown> | null;
}

export interface Source {
  id: string;
  url: string;
  name: string | null;
}

export interface Preparation {
  id: string;
  order: number;
  operation: string;
  description: string | null;
}

export interface Measurement {
  id: string;
  measure: string;
  value: string;
}

export interface FeatureStoreGroup {
  id: string;
  name: string;
  version: string | null;
  origin: string | null;
}

export interface FeatureStore {
  id: string;
  store_name: string;
  groups: FeatureStoreGroup[];
}

export interface Dataset {
  id: string;
  name: string;
  type: "train" | "val" | "test" | "train_cv";
  revision: string | null;
  origin: string | null;
  is_personal_data: boolean | null;
  assumptions: string | null;
  assessment_availability: string | null;
  assessment_quantity: string | null;
  assessment_suitability: string | null;
  potential_biases: string | null;
  preparations: Preparation[];
  measurements: Measurement[];
  feature_stores: FeatureStore[];
}

export interface ModelCard {
  id: string;
  name: string;
  version: string | null;
  base_model: string | null;
  library_name: string | null;
  license: string | null;
  license_name: string | null;
  license_link: string | null;
  training_commit: string | null;
  validation_status: string | null;
  task_type: string | null;
  task_name: string | null;
  tags: string[];
  metrics: Metric[];
  sources: Source[];
  datasets: Dataset[];
  created_at: string;
  updated_at: string;
}

// Create / patch shapes sent to the API
export interface ModelCardCreate {
  name: string;
}

export interface ModelCardPatch {
  name?: string;
  version?: string | null;
  base_model?: string | null;
  library_name?: string | null;
  license?: string | null;
  license_name?: string | null;
  license_link?: string | null;
  training_commit?: string | null;
  validation_status?: string | null;
  task_type?: string | null;
  task_name?: string | null;
  tags?: string[];
}

export interface MetricCreate {
  value: number;
  name: string;
  dataset?: string | null;
  config?: string | null;
}

export interface SourceCreate {
  url: string;
  name?: string | null;
}

export interface PreparationCreate {
  operation: string;
  description?: string | null;
}

export interface MeasurementCreate {
  measure: string;
  value: string;
}

export interface FeatureStoreGroupCreate {
  name: string;
  version?: string | null;
  origin?: string | null;
}

export interface FeatureStoreCreate {
  store_name: string;
  groups: FeatureStoreGroupCreate[];
}

export interface DatasetCreate {
  name: string;
  type: "train" | "val" | "test" | "train_cv";
  revision?: string | null;
  origin?: string | null;
  is_personal_data?: boolean | null;
  assumptions?: string | null;
  assessment_availability?: string | null;
  assessment_quantity?: string | null;
  assessment_suitability?: string | null;
  potential_biases?: string | null;
  preparations?: PreparationCreate[];
  measurements?: MeasurementCreate[];
  feature_stores?: FeatureStoreCreate[];
}

export interface DatasetPatch {
  name?: string | null;
  type?: "train" | "val" | "test" | "train_cv" | null;
  revision?: string | null;
  origin?: string | null;
  is_personal_data?: boolean | null;
  assumptions?: string | null;
  assessment_availability?: string | null;
  assessment_quantity?: string | null;
  assessment_suitability?: string | null;
  potential_biases?: string | null;
}

export interface ModelSystemResponse {
  id: string;
  name: string;
  tier: string;
  lifecycle: string;
  compliance: number;
  role: string | null;
}

export interface PreviewResult {
  tier: TierKey;
  basis: string;
  obligations: string[];
}

// ── AI-assisted registration ──────────────────────────────────────────────
export type ChatRole = "user" | "assistant" | "system";

export interface ChatMessage {
  role: ChatRole;
  content: string;
}

// ── Compliance Advisor (grounded EU AI Act chatbot) ─────────────────────
export interface AdvisorSource {
  kind: "document" | "act";
  ref: string;
  detail: string | null;
  page: number | null;
  document_id: string | null;
  version_id: string | null;
}

export interface AdvisorAnswer {
  answer: string;
  sources: AdvisorSource[];
}

export interface RationaleItem {
  flag: string;
  value: boolean | number;
  rationale: string;
  confidence: number;
}

// Extended classification output from the questionnaire workflow — visible only
// to the compliance officer. Distinct from the legacy bare RationaleItem[].
export interface ClassificationRationale {
  flags: RationaleItem[];
  confidence: number | null;
  reasoning: string | null;
  missing_info: string[];
  org_role?: string;
  org_role_rationale?: string;
}

// One supporting document uploaded in the full-manual override flow.
export interface RegistrationDocument {
  filename: string;
  minio_key: string;
  uploaded_at: string;
}

export interface ClassificationResult {
  tier: TierKey;
  basis: string;
  obligations: string[];
  annex_iii_area: number | null;
}

export interface AssistTurnResponse {
  message: string;
  extracted_fields: Record<string, unknown>;
  next_field: string | null;
  complete: boolean;
  degraded: boolean;
  inferred_flags: RationaleItem[] | null;
  classification: ClassificationResult | null;
}

export interface AssistExtractResponse {
  extracted_fields: Record<string, unknown>;
  notes: string | null;
}

export interface AISystemFormData {
  name: string;
  version: string;
  provider: string;
  org_name: string;
  org_role: OrgRole;
  provider_country: string;
  deployment_country: string | null;
  system_type: SystemType;
  autonomy_level: AutonomyLevel;
  lifecycle: LifecycleKey;
  description: string;
  intended_purpose: string;
  is_gpai: boolean;
  training_compute_flops: number;
  is_chatbot: boolean;
  generates_synthetic_content: boolean;
  subliminal_manipulation: boolean;
  exploits_vulnerability: boolean;
  social_scoring_public: boolean;
  real_time_biometric_public: boolean;
  emotion_recognition_workplace: boolean;
  untargeted_facial_scraping: boolean;
  predictive_policing: boolean;
  biometric_categorisation_sensitive: boolean;
  is_biometric_identification: boolean;
  is_critical_infrastructure: boolean;
  is_education_related: boolean;
  is_employment_related: boolean;
  is_credit_scoring: boolean;
  is_public_service: boolean;
  is_law_enforcement: boolean;
  is_migration: boolean;
  is_judicial_admin: boolean;
}

// Payload for the redesigned registration form. The owner is set server-side to
// the creator, so it is not sent here. contributors is a roster of usernames.
export interface RegisterSystemInput {
  name: string;
  description?: string;
  intended_purpose: string;
  lifecycle?: LifecycleKey;
  planned_rollout_date?: string | null;
  contributors?: string[];
  git_repo_url?: string | null;
  business_owners?: string | null;
}

// A document tracked by the document-indexing service (one current version).
export type IndexingStatus = "pending" | "processing" | "indexed" | "failed";

export interface IndexedDocument {
  id: string;
  ai_system_id: string;
  filename: string;
  mime_type: string | null;
  version_id: string;
  version_label: string;
  status: IndexingStatus;
  stage: string | null;
  chunk_count: number;
  error: string | null;
  created_at: string;
  indexed_at: string | null;
}

export interface PermissionsResponse {
  username: string;
  permissions: string[];
}

export interface ComplianceAssessment {
  id: string;
  ai_system_id: string;
  framework_id: string;
  title: string;
  type: string;
  status: string;
  score: number | null;
  notes: string;
  confirmed_by: string | null;
  tier: TierKey | null;
  org_role: OrgRole | null;
  co_issued_transparency: boolean | null;
  created_at: string;
  updated_at: string;
}

export interface AuditEvent {
  id: string;
  created_at: string;
  actor_username: string;
  action: string;
  resource_type: string;
  resource_id: string;
  ai_system_id: string;
  ai_system_name: string;
  source: string;
}

export interface AuditEventListResponse {
  total: number;
  items: AuditEvent[];
}

// ── Hierarchy Solver (POST /classification/resolve) ──────────────────────────
export interface ResolvedLabel {
  labelId: string;
  result: boolean;
  source: "pipeline" | "user" | "skipped";
  confidence: number | null;
  confidenceBand: "High" | "Medium" | "Low" | null;
  explanation: string | null;
}

export interface ResolveResponse {
  risk: ResolvedLabel;
  transparency: ResolvedLabel | null;
  roles: ResolvedLabel[];
}

export interface LabelOverrides {
  answers?: Record<string, string[]>;
  labels?: Record<string, boolean>;
  riskWinner?: string;
}


