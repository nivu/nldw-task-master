/**
 * Calls to the task routes — spec 008 contracts/api.md §1, §2.
 *
 * Every request goes through `backendFetch` and so through `/api/proxy`, the
 * only path from the browser to the backend: My Tasks reads nothing from
 * Supabase directly (FR-TASK-LIST-08, FR-TASK-VIS-03).
 */

import { backendFetch, upload } from "@/lib/api/backend";
import type {
  AssignedByMeView,
  InboxIn,
  InboxItem,
  InboxMadeTask,
  LifeOsApplied,
  LifeOsDryRun,
  MyTasks,
  MyTasksFilters,
  ProjectTasks,
  QuickAddIn,
  QuickAddPreview,
  TaskAudienceIn,
  TaskBrief,
  TaskCheckinIn,
  TaskComment,
  TaskDetail,
  TaskDraft,
  TaskGoal,
  TaskGoalDraftIn,
  TaskIn,
  TaskLinkable,
  TaskLinkIn,
  TaskOut,
  TaskPatch,
  TaskPerson,
  TaskReview,
  TaskSettings,
  TaskTemplate,
  TrashedTask,
  VoiceNote,
  WaitingView,
} from "@/lib/api/task-types";
import { createClient } from "@/lib/supabase/client";

async function accessToken(): Promise<string> {
  const { data } = await createClient().auth.getSession();
  const token = data.session?.access_token;
  if (!token) {
    // As in portal.ts: a session that went away mid-use goes to sign-in
    // rather than firing a request that is certain to 401.
    window.location.href = "/auth/login";
    throw new Error("Not signed in");
  }
  return token;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  return backendFetch<T>(`/api/v1/tasks${path}`, { ...init, token: await accessToken() });
}

function body(payload: unknown): RequestInit {
  return { body: JSON.stringify(payload) };
}

/** `?a=1&b=2` of the values that are set; "" when none are. */
function query(values: Record<string, string | number | undefined | null>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

// ---------------------------------------------------------------------------
// My Tasks and one task
// ---------------------------------------------------------------------------

export const getMyTasks = (filters: MyTasksFilters = {}) =>
  call<MyTasks>(`${query({ ...filters })}`);

export const getTask = (id: string) => call<TaskDetail>(`/${id}`);

export const createTask = (input: TaskIn) =>
  call<TaskOut>("", { method: "POST", ...body(input) });

export const updateTask = (id: string, changes: TaskPatch) =>
  call<TaskOut>(`/${id}`, { method: "PATCH", ...body(changes) });

export const completeTask = (id: string) => call<TaskOut>(`/${id}/complete`, { method: "POST" });

export const reopenTask = (id: string) => call<TaskOut>(`/${id}/reopen`, { method: "POST" });

export const deleteTask = (id: string) =>
  call<{ deleted: true }>(`/${id}`, { method: "DELETE" });

export const restoreTask = (id: string) => call<TaskOut>(`/${id}/restore`, { method: "POST" });

export const getTaskTrash = () => call<TrashedTask[]>("/trash");

// ---------------------------------------------------------------------------
// Links
// ---------------------------------------------------------------------------

export const addTaskLink = (id: string, link: TaskLinkIn) =>
  call<TaskOut>(`/${id}/links`, { method: "POST", ...body(link) });

/** `linkId` is a `links[].id`, or for the project link the `project.id`. */
export const removeTaskLink = (id: string, linkId: string) =>
  call<TaskOut>(`/${id}/links/${linkId}`, { method: "DELETE" });

// ---------------------------------------------------------------------------
// Handing work over — phase 2 (FR-TASK-DEL-02 to -04, -06)
// ---------------------------------------------------------------------------

export const acceptTask = (id: string) => call<TaskOut>(`/${id}/accept`, { method: "POST" });

/** Spec 012 FR-AGT-REV-02 — the assignee asks the requester to sign it off. */
export const submitTask = (id: string, note: string) =>
  call<TaskOut>(`/${id}/submit`, { method: "POST", ...body({ note }) });

/** Spec 012 FR-AGT-REV-04 — the requester sends it back with what is missing. */
export const sendBackTask = (id: string, note: string) =>
  call<TaskOut>(`/${id}/send-back`, { method: "POST", ...body({ note }) });

/** Spec 012 FR-AGT-FOL-11 — the assignee answers the task agent's check-in. */
export const answerCheckin = (id: string, payload: TaskCheckinIn) =>
  call<TaskOut>(`/${id}/checkin`, { method: "POST", ...body(payload) });

/** Spec 012 FR-AGT-AI-01 — Claude drafts an outcome; nothing is saved. */
export const draftOutcome = (id: string) =>
  call<{ draft_id: string; status: "queued" }>(`/${id}/draft-outcome`, { method: "POST" });

export const getDraft = (id: string, draftId: string) =>
  call<TaskDraft>(`/${id}/draft-outcome/${draftId}`);

/** Spec 012 FR-AGT-AUTO-02 — Claude proposes tasks for a goal; nothing is
 *  saved until a proposal is confirmed. */
export const createGoal = (goal: string) =>
  call<{ goal_id: string; status: "queued" }>("/goals", { method: "POST", ...body({ goal }) });

export const getGoal = (goalId: string) => call<TaskGoal>(`/goals/${encodeURIComponent(goalId)}`);

/** Without `draft`, the proposal is confirmed as Claude wrote it. */
export const confirmGoalCandidate = (goalId: string, index: number, draft?: TaskGoalDraftIn) =>
  call<TaskOut>(`/goals/${encodeURIComponent(goalId)}/confirm`, {
    method: "POST",
    ...body(draft ? { index, draft } : { index }),
  });

export const dropGoalCandidate = (goalId: string, index: number) =>
  call<{ dropped: true }>(`/goals/${encodeURIComponent(goalId)}/drop`, { method: "POST", ...body({ index }) });

export const handBackTask =(id: string, note: string) =>
  call<TaskOut>(`/${id}/hand-back`, { method: "POST", ...body({ note }) });

export const getTaskComments = (id: string) => call<TaskComment[]>(`/${id}/comments`);

export const addTaskComment = (id: string, text: string) =>
  call<TaskComment>(`/${id}/comments`, { method: "POST", ...body({ body: text }) });

export const deleteTaskComment = (id: string, commentId: string) =>
  call<{ deleted: true }>(`/${id}/comments/${commentId}`, { method: "DELETE" });

export const getTaskSettings = () => call<TaskSettings>("/settings");

export const updateTaskSettings = (changes: Partial<TaskSettings>) =>
  call<TaskSettings>("/settings", { method: "PATCH", ...body(changes) });

/** Phase 3 — adds a starter template's recurring task (FR-TASK-RRULE-05). */
export const addTaskTemplate = (key: TaskTemplate["key"]) =>
  call<TaskOut>(`/templates/${key}`, { method: "POST" });

// ---------------------------------------------------------------------------
// Views, the project panel and the brief — phase 2 (FR-TASK-VIEW-01 to -03,
// FR-TASK-BRIEF-01)
// ---------------------------------------------------------------------------

export const getWaitingTasks = () => call<WaitingView>("?view=waiting");

export const getAssignedByMe = () => call<AssignedByMeView>("?view=assigned_by_me");

export const getProjectTasks = (projectId: string, includeClosed = false) =>
  call<ProjectTasks>(
    `/project/${encodeURIComponent(projectId)}${query({ include_closed: includeClosed ? "true" : undefined })}`
  );

export const getTaskBrief = () => call<TaskBrief>("/brief");

// ---------------------------------------------------------------------------
// Drafts: who sees, who may be assigned, what may be linked, quick add
// ---------------------------------------------------------------------------

export const getTaskAudience = (draft: TaskAudienceIn) =>
  call<{ visible_to: string }>("/audience", { method: "POST", ...body(draft) });

export const getTaskPeople = (
  filters: { q?: string; workspace_id?: string | null; project_id?: string | null } = {}
) => call<TaskPerson[]>(`/people${query(filters)}`);

export const getTaskLinkable = (q: string) => call<TaskLinkable>(`/linkable${query({ q })}`);

export const previewQuickAdd = (input: QuickAddIn) =>
  call<QuickAddPreview>("/quick-add/preview", { method: "POST", ...body(input) });

// ---------------------------------------------------------------------------
// The Life OS import — owner only (FR-TASK-IMP-01). The CSV goes up as
// multipart through the proxy, which carries uploads up to 4 MB.
// ---------------------------------------------------------------------------

export const dryRunLifeOs = async (file: File, owners?: Record<string, string | null>) => {
  const form = new FormData();
  form.set("file", file);
  if (owners) form.set("mapping", JSON.stringify({ owners }));
  return upload<LifeOsDryRun>("/api/v1/tasks/import/dry-run", form, await accessToken());
};

export const applyLifeOs = async (runId: string, file: File) => {
  const form = new FormData();
  form.set("file", file);
  return upload<LifeOsApplied>(
    `/api/v1/tasks/import/${encodeURIComponent(runId)}/apply`,
    form,
    await accessToken()
  );
};

// ---------------------------------------------------------------------------
// Voice capture, phase 4 (FR-TASK-VOICE-01 to -05). The note goes up as
// multipart through the proxy, at most 4 MB.
// ---------------------------------------------------------------------------

export const uploadVoiceNote = async (file: File) => {
  const form = new FormData();
  form.set("file", file);
  return upload<{ upload_id: string; status: "uploaded" }>("/api/v1/tasks/voice", form, await accessToken());
};

export const getVoiceNote = (uploadId: string) => call<VoiceNote>(`/voice/${encodeURIComponent(uploadId)}`);

/** A task candidate saves a task; an inbox candidate an inbox item. */
export const confirmVoiceCandidate = (uploadId: string, index: number, draft?: TaskIn | InboxIn) =>
  call<TaskOut | InboxItem>(`/voice/${encodeURIComponent(uploadId)}/confirm`, {
    method: "POST",
    ...body(draft ? { index, draft } : { index }),
  });

export const dropVoiceCandidate = (uploadId: string, index: number) =>
  call<{ handled: true }>(`/voice/${encodeURIComponent(uploadId)}/drop`, { method: "POST", ...body({ index }) });

// ---------------------------------------------------------------------------
// The Ideas and Reading inbox and the weekly review, phase 4
// (FR-TASK-INBOX-01, -02, FR-TASK-REVIEW-01)
// ---------------------------------------------------------------------------

export const getInbox = () => call<InboxItem[]>("/inbox");

export const addInboxItem = (input: InboxIn) =>
  call<InboxItem>("/inbox", { method: "POST", ...body(input) });

/** With `task`, the task is made from those fields; without, from the item. */
export const makeTaskFromInbox = (id: string, task?: TaskIn) =>
  call<InboxMadeTask>(`/inbox/${encodeURIComponent(id)}/make-task`, {
    method: "POST",
    ...(task ? body(task) : {}),
  });

export const archiveInboxItem = (id: string) =>
  call<InboxItem>(`/inbox/${encodeURIComponent(id)}/archive`, { method: "POST" });

export const getTaskReview = () => call<TaskReview>("/review");

export const dismissTaskReview = () =>
  call<{ dismissed_week: string }>("/review/dismiss", { method: "POST" });
