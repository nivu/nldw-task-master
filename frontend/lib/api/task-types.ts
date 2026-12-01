/**
 * Tasks' API types — spec 008 contracts/api.md §0.1, §1, §1.1, §2.
 *
 * Mirrors `backend/app/schemas/tasks.py` and the `TaskOut` the backend
 * returns, by hand, as `crm-types.ts` mirrors `schemas/crm.py`.
 */

import type { TodaySection, ToReviewSection } from "@/lib/api/crm-types";

export type TaskKind = "private" | "shared_personal" | "crm" | "project";
export type TaskStatus = "open" | "waiting" | "done" | "cancelled";
export type TaskBucket = "today" | "this_week" | "this_month" | "later";
export type TaskPriority = "urgent" | "high" | "normal" | "low";
export type TaskSource =
  | "manual"
  | "nldw"
  | "voice"
  | "email_commitment"
  | "meeting_action"
  | "rule"
  | "import";
export type TaskLinkType = "company" | "person" | "opportunity" | "campaign" | "tva_project";

export interface TaskPersonRef {
  id: string | null;
  name: string | null;
}

export interface TaskLinkOut {
  id: string;
  record_type: Exclude<TaskLinkType, "tva_project">;
  record_id: string;
  name: string | null;
}

/** Contracts §0.1 — the task as returned. */
export interface TaskOut {
  id: string;
  kind: TaskKind;
  title: string;
  notes: string | null;
  status: TaskStatus;
  status_label: string;
  bucket: TaskBucket | null;
  bucket_label: string | null;
  effective_bucket: TaskBucket | null;
  /** YYYY-MM-DD */
  due_on: string | null;
  days_overdue: number;
  priority: TaskPriority;
  priority_label: string;
  tags: string[];
  assignee: TaskPersonRef;
  created_by: TaskPersonRef;
  waiting_on: { id: string | null; label: string | null } | null;
  /** `{private: true}` when the reader may not see the parent (FR-TASK-DATA-09). */
  parent: { id: string; title: string } | { private: true } | null;
  subtask_count: number;
  workspace: { id: string; key: string; name: string } | null;
  category: { id: string; label: string | null } | null;
  links: TaskLinkOut[];
  /** FR-TASK-VIS-07: absent, name only, or id and name. */
  project: { id: string; name: string } | { name: string } | null;
  source: TaskSource;
  source_ref: string | null;
  visible_to: string;
  may: { edit: boolean; status_only: boolean; delete: boolean };
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  /** Phase 2 (FR-TASK-DEL-02): given to the reader by someone else and not
   *  yet accepted. */
  new: boolean;
  accepted_at: string | null;
  /** Phase 3 (FR-TASK-RRULE-01): an RRULE body such as
   *  `FREQ=WEEKLY;BYDAY=MO,TH`, or null. */
  recurrence: string | null;
  /** Spec 012 FR-AGT-OUT-01: what done looks like, or null. */
  outcome: string | null;
  /** Spec 012 FR-AGT-OUT-01: at most five checks; empty without an outcome. */
  criteria: string[];
  /** Spec 012 FR-AGT-REV-01 to -05. */
  sign_off: TaskSignOff;
}

/** Spec 012 — whether the task needs sign-off, when it was submitted, and
 *  what the reader may do about it. */
export interface TaskSignOff {
  needed: boolean;
  submitted_at: string | null;
  /** Spec 012 FR-AGT-FOL-10: the stored "Agent follows up" switch. */
  follow: boolean;
  /** Spec 012 FR-AGT-FOL-01: the task agent follows this task now. */
  following: boolean;
  /** Spec 012 FR-AGT-AUTO-05: the task agent approves it when Claude reads
   *  every check as met. */
  routine: boolean;
  may: {
    set_outcome: boolean;
    submit: boolean;
    approve: boolean;
    send_back: boolean;
    set_follow: boolean;
    /** Spec 012 FR-AGT-AI-01: "Draft with Claude" is offered. */
    draft: boolean;
    /** Spec 012 FR-AGT-AUTO-05: the routine checkbox is offered. */
    set_routine: boolean;
  };
}

/** Spec 012 contracts §8.2 — Claude's reading of the current submission. */
export interface TaskVerdict {
  status: "queued" | "done" | "failed" | "skipped";
  model: string | null;
  generated_at: string | null;
  results: {
    criterion: string;
    result: "met" | "not_met" | "cannot_tell";
    label: string;
    reason: string;
  }[];
  error: string | null;
}

/** Spec 012 contracts §8.4 — GET /tasks/{id}/draft-outcome/{draft_id}. */
export interface TaskDraft {
  status: "queued" | "done" | "failed" | "skipped";
  outcome: string | null;
  criteria: string[];
  error: string | null;
}

/** Spec 012 contracts §9.5 — one task Claude proposes for a goal. */
export interface TaskGoalCandidate {
  index: number;
  title: string;
  outcome: string;
  criteria: string[];
  assignee: { id: string; name: string } | null;
  handled: boolean;
}

/** Spec 012 contracts §9.5 — GET /tasks/goals/{goal_id}. */
export interface TaskGoal {
  status: "queued" | "ready" | "failed" | "skipped" | "closed";
  candidates: TaskGoalCandidate[];
  error: string | null;
}

/** Spec 012 contracts §9.5 — a proposal as edited before it is confirmed. */
export interface TaskGoalDraftIn {
  title: string;
  outcome: string;
  criteria: string[];
  /** Null means the requester. */
  assignee_id: string | null;
  /** YYYY-MM-DD */
  due_on: string | null;
}

/** Spec 012 contracts §7.3 — the reader's open check-in on the task. */
export interface TaskCheckin {
  id: string;
  asked_at: string;
  rule: "overdue" | "due_soon" | "untouched";
  why: string;
}

/** Spec 012 contracts §7.4 — POST /tasks/{id}/checkin. */
export interface TaskCheckinIn {
  answer: "on_track" | "blocked" | "more_time";
  note?: string | null;
  /** YYYY-MM-DD */
  due_on?: string | null;
}

/** Contracts §2 — GET /tasks/{id}/comments (FR-TASK-DEL-04). */
export interface TaskComment {
  id: string;
  author: TaskPersonRef;
  body: string;
  /** A hand-back's note is kept as a comment (FR-TASK-DEL-03); spec 012
   *  adds a submission's note (`evidence`), a send-back's (`sent_back`) and
   *  an answer to the task agent's check-in (`checkin`). */
  kind: "comment" | "hand_back" | "evidence" | "sent_back" | "checkin";
  created_at: string;
  may_delete: boolean;
}

/** Contracts §2 — a starter template, listed from phase 3 (FR-TASK-RRULE-05). */
export interface TaskTemplate {
  key: "invoice_follow_ups" | "pipeline_review" | "statutory_dates" | "payroll_check";
  title: string;
  /** The recurrence in words; null while the template is not available. */
  repeats: string | null;
  /** False for the statutory dates until the owner supplies them. */
  available: boolean;
}

/** Contracts §2 — GET/PATCH /tasks/settings (FR-TASK-DEL-06; phase 3 lists
 *  the templates). */
export interface TaskSettings {
  nudge_days: number;
  templates?: TaskTemplate[];
}

export interface TaskHistoryEntry {
  at: string;
  actor_name: string | null;
  /** Spec 012 contracts §9.3: the audit row's actor label. */
  actor_kind: "user" | "system" | "import" | "sync" | "agent" | null;
  action: string;
  changes: { field: string; before: unknown; after: unknown }[];
}

/** GET /tasks/{id}. */
export interface TaskDetail extends TaskOut {
  subtasks: TaskOut[];
  history: TaskHistoryEntry[];
  /** Spec 012 FR-AGT-REV-04: the submission and send-back notes, oldest first. */
  sign_off_notes: TaskComment[];
  /** Spec 012 FR-AGT-FOL-11: set only for the person it was asked of. */
  checkin: TaskCheckin | null;
  /** Spec 012 FR-AGT-AI-02, -06: null unless submitted with tasks_ai on. */
  verdict: TaskVerdict | null;
}

/** GET /tasks — My Tasks. */
export interface MyTasks {
  /** The caller's own today, YYYY-MM-DD. */
  as_of: string;
  timezone: string;
  sections: Record<TaskBucket, TaskOut[]>;
  closed: TaskOut[];
  /** `<updated_at>,<id>`, passed back as `closed_before`; null on the last page. */
  next_closed: string | null;
}

export interface MyTasksFilters {
  tag?: string;
  priority?: TaskPriority;
  link_type?: TaskLinkType;
  link_id?: string;
  q?: string;
  closed_limit?: number;
  closed_before?: string;
}

/** Contracts §2 — GET /tasks?view=waiting (FR-TASK-VIEW-01). */
export interface WaitingTask extends TaskOut {
  /** Days since the task was created, in the reader's own day. */
  age_days: number;
}

export interface WaitingView {
  groups: { waiting_on: { id: string | null; label: string }; tasks: WaitingTask[] }[];
}

/** Contracts §2 — GET /tasks?view=assigned_by_me (FR-TASK-VIEW-02). */
export interface AssignedByMeView {
  tasks: TaskOut[];
}

/** Contracts §2 — GET /tasks/project/{project_id} (FR-TASK-VIEW-03). */
export interface ProjectTasks {
  project: { id: string; name: string };
  tasks: TaskOut[];
}

/** Contracts §2 — GET /tasks/brief (FR-TASK-BRIEF-01). */
export interface TaskBrief {
  /** The reader's own today, YYYY-MM-DD. */
  as_of: string;
  today: TaskOut[];
  overdue: TaskOut[];
  /** Waiting tasks the reader created, untouched for their nudge days. */
  nudge: (TaskOut & { idle_days: number })[];
  /** Each workspace's CRM Today sections, exactly as CRM Today gives them:
   *  since 009, To review among them (split it out with `splitToReview`). */
  workspaces: { workspace: { key: string; name: string }; sections: (TodaySection | ToReviewSection)[] }[];
}

/** GET /tasks/trash. */
export interface TrashedTask extends TaskOut {
  deleted_at: string;
  days_left: number;
}

export interface TaskLinkIn {
  record_type: TaskLinkType;
  record_id: string;
}

/** Contracts §1.1 — POST /tasks. */
export interface TaskIn {
  title: string;
  notes?: string | null;
  due_on?: string | null;
  bucket?: TaskBucket | null;
  priority?: TaskPriority;
  tags?: string[];
  assignee_id?: string | null;
  assignee?: string | null;
  links?: TaskLinkIn[];
  parent_id?: string | null;
  status?: "open" | "waiting";
  waiting_on_id?: string | null;
  waiting_on_text?: string | null;
  category_id?: string | null;
}

/** Contracts §1.1 — PATCH /tasks/{id}: only the fields sent change. */
export interface TaskPatch {
  title?: string;
  notes?: string | null;
  status?: TaskStatus;
  due_on?: string | null;
  bucket?: TaskBucket;
  priority?: TaskPriority;
  tags?: string[];
  assignee_id?: string;
  parent_id?: string | null;
  waiting_on_id?: string | null;
  waiting_on_text?: string | null;
  category_id?: string | null;
  /** Phase 3: null ends the series (FR-TASK-RRULE-04). */
  recurrence?: string | null;
  /** Spec 012 FR-AGT-OUT-02: the requester only; null removes it. */
  outcome?: string | null;
  criteria?: string[];
  /** Spec 012 FR-AGT-FOL-10: the requester only. */
  follow?: boolean;
  /** Spec 012 FR-AGT-AUTO-05: the requester only. */
  routine?: boolean;
  expect_updated_at?: string;
}

/** POST /tasks/audience. */
export interface TaskAudienceIn {
  assignee_id?: string | null;
  links: TaskLinkIn[];
}

/** GET /tasks/people. */
export interface TaskPerson {
  id: string;
  display_name: string;
  email: string;
}

/** GET /tasks/linkable. */
export interface TaskLinkable {
  records: {
    workspace_key: string;
    record_type: Exclude<TaskLinkType, "tva_project">;
    record_id: string;
    name: string | null;
  }[];
  projects: { id: string; name: string; status: string }[];
}

/** POST /tasks/quick-add/preview. */
export interface QuickAddIn {
  text: string;
  answers?: { date?: string; assignee_id?: string };
}

export interface QuickAddQuestion {
  kind: "date" | "assignee";
  prompt: string;
  options: { value: string; label: string }[];
}

export interface QuickAddPreview {
  draft: {
    title: string;
    due_on: string | null;
    due_weekday: string | null;
    bucket: TaskBucket;
    tags: string[];
    assignee: { id: string; name: string };
    links: TaskLinkIn[];
  };
  visible_to: string;
  /** Non-empty: Save stays disabled (FR-TASK-ADD-02). */
  questions: QuickAddQuestion[];
}

/** POST /tasks/import/dry-run — the Life OS import (FR-TASK-IMP-01 to -04). */
export interface LifeOsCounts {
  rows: number;
  open: number;
  waiting: number;
  done: number;
  cancelled: number;
  skipped: number;
  existing: number;
  repeated: number;
}

export interface LifeOsOwner {
  value: string;
  proposed_email: string | null;
  proposed_name: string | null;
  mapped: boolean;
}

export interface LifeOsDryRun {
  run_id: string;
  counts: LifeOsCounts;
  owners: LifeOsOwner[];
  unmapped: { owners: string[]; status: string[]; priority: string[] };
  owners_without_tasks: string[];
  ambiguous_dates: { row: number; value: string; read_as: string }[];
  waiting_as_life_os: number;
  /** Non-empty: the real run is refused. */
  blocking: string[];
}

/** POST /tasks/import/{run_id}/apply. */
export interface LifeOsApplied {
  run_id: string;
  counts: { created: number; existing: number; repeated: number; skipped: number };
}

/** GET /tasks/voice/{upload_id} — a voice note and its candidates
 *  (FR-TASK-VOICE-03, -04). */
export type VoiceStatus = "uploaded" | "transcribing" | "transcribed" | "failed" | "done";

export interface VoiceInboxDraft {
  kind: "idea" | "link" | "note";
  title: string;
  url: string | null;
  tags: string[];
}

interface VoiceCandidateBase {
  index: number;
  /** Null once the transcript is cleared (FR-TASK-VOICE-05). */
  text: string | null;
  handled: boolean;
}

export type VoiceCandidate =
  | (VoiceCandidateBase & { kind: "task"; draft?: QuickAddPreview["draft"]; questions?: QuickAddQuestion[] })
  | (VoiceCandidateBase & { kind: "inbox"; draft?: VoiceInboxDraft });

export interface VoiceNote {
  status: VoiceStatus;
  candidates: VoiceCandidate[];
  error: string | null;
}

/** The Ideas and Reading inbox, phase 4 (FR-TASK-INBOX-01, -02): an item
 *  as returned, private to its owner. */
export type InboxKind = "idea" | "link" | "note";

export interface InboxItem {
  id: string;
  kind: InboxKind;
  kind_label: string;
  title: string;
  url: string | null;
  notes: string | null;
  tags: string[];
  created_at: string;
  processed_at: string | null;
  archived: boolean;
  /** The task it became. */
  task_id: string | null;
}

/** POST /tasks/inbox and `inbox_add`. */
export interface InboxIn {
  kind: InboxKind;
  title: string;
  url?: string | null;
  notes?: string | null;
  tags?: string[];
}

/** POST /tasks/inbox/{id}/make-task. */
export interface InboxMadeTask {
  item: InboxItem;
  task: TaskOut;
}

/** GET /tasks/review — the weekly review panel (FR-TASK-REVIEW-01). */
export interface TaskReview {
  /** True on the reader's Monday unless dismissed for the week. */
  show: boolean;
  week_start: string;
  this_week: TaskOut[];
  this_month: TaskOut[];
  waiting_over_7_days: WaitingTask[];
  inbox: InboxItem[];
}
