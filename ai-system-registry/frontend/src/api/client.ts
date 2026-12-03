import type {
  AISystem, ModelCard, ModelCardCreate, ModelCardPatch, Metric,
  Source, Dataset, MetricCreate, SourceCreate, DatasetCreate,
  DatasetPatch, ModelSystemResponse, AISystemFormData, PermissionsResponse,
  UserSummary, ChatMessage, AssistTurnResponse, AssistExtractResponse, ClassificationResult,
  RegisterSystemInput, IndexedDocument, AssessmentRow,
  ComplianceAssessment, AuditEventListResponse,
  AssessmentState, QuestionState, QuestionComment,
  AdvisorAnswer, AssessmentFile, ResolveResponse, LabelOverrides,
} from "../types"

const API_BASE = import.meta.env.VITE_REGISTRY_API_BASE;
const USERS_API_BASE = import.meta.env.VITE_USERS_API_BASE;
const INDEXING_API_BASE = import.meta.env.VITE_INDEXING_API_BASE;
const COMPLIANCE_API_BASE = import.meta.env.VITE_COMPLIANCE_API_BASE;
const AUDIT_API_BASE = import.meta.env.VITE_AUDIT_API_BASE;
export const HEALTH_URL = API_BASE.replace("/v1", "") + "/health";

async function request<T>(path: string, options: RequestInit = {}, base: string = API_BASE): Promise<T> {
  const res = await fetch(`${base}${path}`, options);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.status === 204 ? (null as T) : res.json();
}

export const api = {
  getSystems: () => request<AISystem[]>("/systems?limit=200"),
  getSystem: (id: string) => request<AISystem>(`/systems/${id}`),
  deleteSystem: (id: string) => request<null>(`/systems/${id}`, { method: "DELETE" }),
  // Cross-service read into the compliance backend: one broad fetch of all
  // assessments (max backend limit), grouped client-side by ai_system_id to
  // derive the Systems-table assessment state. Uses VITE_COMPLIANCE_API_BASE.
  getAllAssessments: () =>
    request<AssessmentRow[]>("/assessments?limit=500", {}, COMPLIANCE_API_BASE),
  updateSystem: (id: string, data: Partial<AISystemFormData & RegisterSystemInput>) =>
    request<AISystem>(`/systems/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  intake: (data: RegisterSystemInput) =>
    request<{ system: AISystem; classification: unknown }>("/intake", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }).then((r) => r.system),
  // ── System ↔ Model links (dead code, rework deferred) ────────────────────
  // ponytail: these endpoints exist but no UI calls them yet; rework together
  // with the System↔Model link UI pass.
  getSystemModels: (systemId: string) =>
    request<Array<ModelCard & { role: string | null }>>(`/systems/${systemId}/models`),
  addSystemModel: (systemId: string, modelCardId: string, role?: string) =>
    request<ModelCard & { role: string | null }>(`/systems/${systemId}/models`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_card_id: modelCardId, role }),
    }),
  removeSystemModel: (systemId: string, modelCardId: string) =>
    request<null>(`/systems/${systemId}/models/${modelCardId}`, { method: "DELETE" }),

  // AI-assisted registration — one stateless turn (frontend resends transcript + fields).
  assistTurn: (transcript: ChatMessage[], fields: Record<string, unknown>) =>
    request<AssistTurnResponse>("/intake/assist/turn", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcript, fields }),
    }),

  // AI-assisted registration — extract fields from an uploaded document/image.
  assistExtract: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<AssistExtractResponse>("/intake/assist/extract", { method: "POST", body: fd });
  },

  // Register with AI-collected fields + inferred flags + rationale; returns the classified system.
  intakeAssisted: (data: Record<string, unknown>) =>
    request<{ system: AISystem; classification: ClassificationResult }>("/intake", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  // Engineer AI-assisted registration — one stateless turn, fetches owner fields from DB via system_id.
  engineerAssistTurn: (systemId: string, transcript: ChatMessage[], fields: Record<string, unknown>) =>
    request<AssistTurnResponse>(`/intake/assist/engineer/${encodeURIComponent(systemId)}/turn`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcript, fields }),
    }),

  // Engineer AI-assisted registration — extract technical fields from an uploaded document/image.
  engineerAssistExtract: (systemId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<AssistExtractResponse>(`/intake/assist/engineer/${encodeURIComponent(systemId)}/extract`, { method: "POST", body: fd });
  },

  // Merge field confirmation state — only the keys sent are merged, never replaced wholesale.
  patchFieldConfirmations: (systemId: string, confirmations: Record<string, boolean>) =>
    request<AISystem>(`/systems/${encodeURIComponent(systemId)}/field-confirmations`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirmations }),
    }),

  // Merge questionnaire answers — only the keys sent are merged. section="business"
  // merges at the top level; section="technical" merges into the nested "technical"
  // sub-object (AI-mode free-text technical answers).
  patchQuestionnaireAnswers: (systemId: string, answers: Record<string, string>, section: "business" | "technical" = "business") =>
    request<AISystem>(`/systems/${encodeURIComponent(systemId)}/questionnaire`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answers, section }),
    }),

  // ── Single-page assessment (#346 / #314) ─────────────────────────────────────
  // All routes under /systems/{id}/assessment. openAssessment triggers the one-time
  // AI prefill + classification (idempotent); the rest are per-question actions.
  openAssessment: (systemId: string) =>
    request<AssessmentState>(`/systems/${encodeURIComponent(systemId)}/assessment/open`, {
      method: "POST",
    }),
  // Archive the approved cycle and begin a fresh one (owner-only; registry-side).
  startNewAssessment: (systemId: string) =>
    request<AssessmentState>(
      `/systems/${encodeURIComponent(systemId)}/assessment/start-new`,
      { method: "POST" },
    ),
  // Current cycle by default; pass assessmentId to view a specific (historical)
  // cycle read-only ("View results").
  getAssessmentState: (systemId: string, assessmentId?: string) =>
    request<AssessmentState>(
      `/systems/${encodeURIComponent(systemId)}/assessment/state${assessmentId ? `?assessment_id=${encodeURIComponent(assessmentId)}` : ""}`,
    ),
  // Compliance Advisor — one stateless, grounded chat turn (frontend holds + resends transcript).
  advisorAsk: (systemId: string, message: string, transcript: ChatMessage[]) =>
    request<AdvisorAnswer>(
      `/systems/${encodeURIComponent(systemId)}/advisor/ask`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, transcript }),
      },
    ),
  saveAnswer: (systemId: string, questionKey: string, answer: string) =>
    request<QuestionState>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/answer`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ answer }) },
    ),
  confirmQuestion: (systemId: string, questionKey: string) =>
    request<{ question_key: string; confirmed: boolean }>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/confirm`,
      { method: "POST" },
    ),
  unconfirmQuestion: (systemId: string, questionKey: string) =>
    request<{ question_key: string; confirmed: boolean }>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/unconfirm`,
      { method: "POST" },
    ),
  listComments: (systemId: string, questionKey: string, assessmentId?: string) =>
    request<QuestionComment[]>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/comments${assessmentId ? `?assessment_id=${encodeURIComponent(assessmentId)}` : ""}`,
    ),
  addComment: (systemId: string, questionKey: string, body: string) =>
    request<QuestionComment>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/comments`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ body }) },
    ),
  deleteComment: (systemId: string, questionKey: string, commentId: string) =>
    request<null>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/comments/${encodeURIComponent(commentId)}`,
      { method: "DELETE" },
    ),
  assignQuestion: (systemId: string, questionKey: string, assigneeUsername: string) =>
    request<QuestionState>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/assign`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ assignee_username: assigneeUsername }) },
    ),
  unassignQuestion: (systemId: string, questionKey: string) =>
    request<null>(
      `/systems/${encodeURIComponent(systemId)}/assessment/questions/${encodeURIComponent(questionKey)}/assign`,
      { method: "DELETE" },
    ),
  finalizeAssessment: (systemId: string) =>
    request<AssessmentState>(`/systems/${encodeURIComponent(systemId)}/assessment/finalize`, {
      method: "POST",
    }),
  submitAssessmentToCO: (systemId: string, note?: string) =>
    request<AssessmentState>(`/systems/${encodeURIComponent(systemId)}/assessment/submit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note: note ?? null }),
    }),
  // Compliance Officer end view (#348).
  issueClassification: (
    systemId: string,
    data: {
      tier: string;
      transparency: boolean;
      note?: string;
      confirmed: boolean;
      org_role?: string;
      co_answers?: Record<string, string[]>;
    },
  ) =>
    request<AssessmentState>(`/systems/${encodeURIComponent(systemId)}/assessment/issue`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  rejectAssessment: (systemId: string, note: string) =>
    request<AssessmentState>(`/systems/${encodeURIComponent(systemId)}/assessment/reject`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note }),
    }),
  // #481/#498 — autosave the CO's in-review answer overrides + confirm progress
  // (non-destructive; never touches the owner's submitted answers). Only valid while
  // the cycle is locked.
  saveCoAnswers: (
    systemId: string,
    answers: Record<string, string[]>,
    confirmedKeys: string[] = [],
    staleKeys: string[] = [],
  ) =>
    request<AssessmentState>(`/systems/${encodeURIComponent(systemId)}/assessment/co-answers`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        answers,
        confirmed_keys: confirmedKeys,
        stale_keys: staleKeys,
      }),
    }),
  getAssessmentFiles: (systemId: string, assessmentId: string) =>
    request<AssessmentFile[]>(
      `/systems/${encodeURIComponent(systemId)}/assessment/files?assessment_id=${encodeURIComponent(assessmentId)}`,
    ),

  // ── Model Cards ────────────────────────────────────────────────────────────
  getModels: () => request<ModelCard[]>("/model-cards?limit=200"),
  getModelCard: (id: string) => request<ModelCard>(`/model-cards/${id}`),
  createModelCard: (data: ModelCardCreate) =>
    request<ModelCard>("/model-cards", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  patchModelCard: (id: string, data: ModelCardPatch) =>
    request<ModelCard>(`/model-cards/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  deleteModelCard: (id: string) => request<null>(`/model-cards/${id}`, { method: "DELETE" }),

  addMetric: (cardId: string, data: MetricCreate) =>
    request<Metric>(`/model-cards/${cardId}/metrics`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  deleteMetric: (cardId: string, metricId: string) =>
    request<null>(`/model-cards/${cardId}/metrics/${metricId}`, { method: "DELETE" }),

  addSource: (cardId: string, data: SourceCreate) =>
    request<Source>(`/model-cards/${cardId}/sources`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  deleteSource: (cardId: string, sourceId: string) =>
    request<null>(`/model-cards/${cardId}/sources/${sourceId}`, { method: "DELETE" }),

  addDataset: (cardId: string, data: DatasetCreate) =>
    request<Dataset>(`/model-cards/${cardId}/datasets`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  patchDataset: (cardId: string, dsId: string, data: DatasetPatch) =>
    request<Dataset>(`/model-cards/${cardId}/datasets/${dsId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  replaceDataset: (cardId: string, dsId: string, data: DatasetCreate) =>
    request<null>(`/model-cards/${cardId}/datasets/${dsId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  deleteDataset: (cardId: string, dsId: string) =>
    request<null>(`/model-cards/${cardId}/datasets/${dsId}`, { method: "DELETE" }),

  getModelSystems: (modelId: string) => request<ModelSystemResponse[]>(`/model-cards/${modelId}/systems`),

  myPermissions: () => request<PermissionsResponse>("/me/permissions", {}, USERS_API_BASE),

  getUsersByRole: (role: string) =>
    request<UserSummary[]>(`/users/by-role?role=${encodeURIComponent(role)}`, {}, USERS_API_BASE),

  getAllUsers: async (): Promise<Array<{ username: string; firstName: string; lastName: string; role: string }>> => {
    const ROLES = [
      "platform_administrator", "ai_engineer", "ai_compliance_officer",
      "business_owner", "auditor", "executive",
    ];
    const lists = await Promise.all(
      ROLES.map((role) =>
        request<Array<{ username: string; firstName: string; lastName: string }>>(
          `/users/by-role?role=${encodeURIComponent(role)}`,
          {},
          USERS_API_BASE,
        )
          .then((users) => users.map((u) => ({ ...u, role })))
          .catch(() => [] as Array<{ username: string; firstName: string; lastName: string; role: string }>),
      ),
    );
    const seen = new Set<string>();
    return lists.flat().filter((u) => {
      if (seen.has(u.username)) return false;
      seen.add(u.username);
      return true;
    });
  },

  // Questionnaire chatbot — stateful, system must exist in DB.
  questionnaireTurn: (systemId: string, section: "business" | "technical", transcript: ChatMessage[], fields: Record<string, unknown>) =>
    request<AssistTurnResponse>(`/intake/assist/questionnaire/${encodeURIComponent(systemId)}/turn`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ section, transcript, fields }),
    }),

  questionnaireExtract: (systemId: string, section: "business" | "technical", file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<AssistExtractResponse>(`/intake/assist/questionnaire/${encodeURIComponent(systemId)}/extract?section=${section}`, { method: "POST", body: fd });
  },

  // Full-manual supporting documents.
  uploadDocument: (systemId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<AISystem>(`/systems/${encodeURIComponent(systemId)}/documents`, { method: "POST", body: fd });
  },

  getDocumentDownloadUrl: (systemId: string, docIndex: number) =>
    request<{ url: string }>(`/systems/${encodeURIComponent(systemId)}/documents/${docIndex}/download-url`),

  // ── Document indexing service (separate backend, VITE_INDEXING_API_BASE) ─────
  // Upload goes through XMLHttpRequest (not request()/fetch) because we need
  // upload-progress events and a per-request abort — neither of which fetch
  // exposes. The worker indexes the document asynchronously after upload.
  uploadDocumentIndexed: (
    systemId: string,
    file: File,
    opts: { onProgress?: (pct: number) => void; signal?: AbortSignal } = {},
  ): Promise<{ document_id: string; version_id: string; status: string }> =>
    new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      const fd = new FormData();
      fd.append("file", file);
      xhr.open(
        "POST",
        `${INDEXING_API_BASE}/systems/${encodeURIComponent(systemId)}/documents`,
      );
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && opts.onProgress) {
          opts.onProgress(Math.round((e.loaded / e.total) * 100));
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText));
          } catch {
            reject(new Error("Invalid response from indexing service"));
          }
        } else {
          let detail = `HTTP ${xhr.status}`;
          try {
            detail = JSON.parse(xhr.responseText).detail || detail;
          } catch {
            /* keep the status-code message */
          }
          reject(new Error(detail));
        }
      };
      xhr.onerror = () => reject(new Error("Network error"));
      xhr.onabort = () => reject(new DOMException("Aborted", "AbortError"));
      if (opts.signal) {
        if (opts.signal.aborted) {
          xhr.abort();
          return;
        }
        opts.signal.addEventListener("abort", () => xhr.abort());
      }
      xhr.send(fd);
    }),

  listIndexedDocuments: (systemId: string) =>
    request<IndexedDocument[]>(
      `/systems/${encodeURIComponent(systemId)}/documents`,
      {},
      INDEXING_API_BASE,
    ),

  deleteIndexedDocument: (documentId: string) =>
    request<{ deleted: boolean; document_id: string }>(
      `/documents/${encodeURIComponent(documentId)}`,
      { method: "DELETE" },
      INDEXING_API_BASE,
    ),

  // Upload a new VERSION of an existing indexed document (Replace flow). The old
  // version is retained for history; the new one becomes current and is re-indexed.
  // Preferred over create-new + delete-old, which would discard the version history.
  uploadDocumentVersion: (documentId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ document_id: string; version_id: string; status: string }>(
      `/documents/${encodeURIComponent(documentId)}/versions`,
      { method: "POST", body: fd },
      INDEXING_API_BASE,
    );
  },

  // Purge every indexed document for a system. Used when a system (e.g. an abandoned
  // draft registration) is deleted — the registry row and the indexed documents live
  // in separate services with no FK, so this prevents orphaned docs/chunks/MinIO objects.
  deleteIndexedDocumentsForSystem: (systemId: string) =>
    request<{ deleted: boolean; system_id: string; documents_deleted: number }>(
      `/systems/${encodeURIComponent(systemId)}/documents`,
      { method: "DELETE" },
      INDEXING_API_BASE,
    ),

  // ── Compliance assessments (detail page) ──────────────────────────────────
  getAssessmentsForSystem: (systemId: string) =>
    request<ComplianceAssessment[]>(
      `/assessments?ai_system_id=${encodeURIComponent(systemId)}&limit=100`,
      {},
      COMPLIANCE_API_BASE,
    ),

  submitAssessment: (assessmentId: string) =>
    request<ComplianceAssessment>(`/assessments/${encodeURIComponent(assessmentId)}/submit`, { method: "POST" }, COMPLIANCE_API_BASE),

  deleteAssessment: (assessmentId: string) =>
    request<null>(`/assessments/${encodeURIComponent(assessmentId)}`, { method: "DELETE" }, COMPLIANCE_API_BASE),

  abortAssessment: (assessmentId: string) =>
    request<null>(`/assessments/${encodeURIComponent(assessmentId)}/abort`, { method: "POST" }, COMPLIANCE_API_BASE),

  historicizeAssessment: (assessmentId: string) =>
    request<null>(`/assessments/${encodeURIComponent(assessmentId)}/historicize`, { method: "POST" }, COMPLIANCE_API_BASE),

  // Presigned download URL from the indexing service (MinIO). Pass version_id to
  // open the exact version a retrieval citation came from.
  getDocumentDownloadUrlIndexed: (documentId: string, versionId?: string) =>
    request<{ url: string }>(
      `/documents/${encodeURIComponent(documentId)}/download-url` +
        (versionId ? `?version_id=${encodeURIComponent(versionId)}` : ""),
      {},
      INDEXING_API_BASE,
    ),

  // ── Hierarchy Solver tester ────────────────────────────────────────────────
  runQuestionnaire: (systemId: string) =>
    request<{ run_key: string; presigned_url: string; result: unknown }>(
      `/systems/${encodeURIComponent(systemId)}/questionnaire-llm-run`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" },
    ),

  runClassification: (systemId: string, questionnaireRunKey: string) =>
    request<{ run_key: string; presigned_url: string; result: unknown }>(
      `/systems/${encodeURIComponent(systemId)}/classification-llm-run`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ questionnaire_run_key: questionnaireRunKey }),
      },
    ),

  resolveClassification: (systemId: string, overrides: LabelOverrides) =>
    request<ResolveResponse>(
      `/systems/${encodeURIComponent(systemId)}/classification/resolve`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(overrides),
      },
    ),
};

export const auditApi = {
  listEvents: (systemId: string, limit = 5, offset = 0) =>
    request<AuditEventListResponse>(
      `/events?ai_system_id=${encodeURIComponent(systemId)}&limit=${limit}&offset=${offset}&sort=desc`,
      {},
      AUDIT_API_BASE,
    ),
};

