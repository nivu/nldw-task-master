"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { CheckIn } from "@/components/tasks/check-in";
import { LinkPicker, type PickedLink } from "@/components/tasks/link-picker";
import { PersonPicker } from "@/components/tasks/person-picker";
import { FOCUS_CLASS, SELECT_CLASS } from "@/components/tasks/task-row";
import { VisibleTo } from "@/components/tasks/visible-to";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import type {
  TaskBucket,
  TaskComment,
  TaskDetail,
  TaskOut,
  TaskPatch,
  TaskPerson,
  TaskPriority,
  TaskStatus,
  TaskVerdict,
} from "@/lib/api/task-types";
import { errorMessage } from "@/lib/api/portal";
import {
  acceptTask,
  addTaskComment,
  answerCheckin,
  addTaskLink,
  completeTask,
  deleteTaskComment,
  draftOutcome,
  getDraft,
  getTask,
  getTaskComments,
  handBackTask,
  removeTaskLink,
  sendBackTask,
  submitTask,
  updateTask,
} from "@/lib/api/tasks";
import { OBJECT_PATH } from "@/lib/crm/view-fields";
import {
  BUCKET_LABEL,
  dueText,
  LINK_TYPE_LABEL,
  overdueText,
  PRIORITIES,
  PRIORITY_LABEL,
  SECTIONS,
  STATUS_LABEL,
} from "@/lib/tasks/labels";
import { cn } from "@/lib/utils";

/**
 * The task panel — spec 008 FR-TASK-LIST-06, FR-TASK-VIS-08; TP-16; plan
 * §5.6.
 *
 * Every field, its links (each opening its record or project when the
 * reader may see it), its parent and subtasks, who can see it, and its
 * history as the backend allows it (FR-TASK-VIS-05). A new assignee or link
 * is shown with who will then see the task (`POST /tasks/audience`) before
 * it is saved. What the reader may change follows `may`: everything, the
 * status only (a CRM Viewer, `007` Q-57) or nothing (TP-02).
 *
 * With phase 2 on (`delegation`, FR-TASK-DEL-02 to -04): Accept for a task
 * someone else gave the reader, Hand back with a note for its assignee when
 * they are not its creator, and the task's comments, which anyone who may
 * see it reads and only their author deletes.
 *
 * With phase 3 on (`recurring`, FR-TASK-RRULE-01 to -04): Repeats, picked
 * from daily, weekly on chosen days, monthly on a day or yearly (on the due
 * date's day), saved as an RRULE body; a recurring task needs a due date,
 * and Does not repeat ends the series.
 *
 * Spec 012 S1 (FR-AGT-OUT-01, -02, FR-AGT-REV-01 to -05): the Outcome
 * block, shown when the task has an outcome or the reader may set one. The
 * requester writes what done looks like and up to five checks; the assignee
 * submits with a note; the requester approves (marks it done) or sends it
 * back with what is missing. What the reader may do follows `sign_off.may`.
 *
 * Spec 012 S2 (FR-AGT-FOL-10, -11): the task agent's check-in, answered here
 * by the person it was asked of; and "Agent follows up", which the
 * requester turns on or off in the Outcome block.
 *
 * Spec 012 S3 (FR-AGT-AI-01, -02, -06): "Draft with Claude" fills the
 * outcome and checks being edited (nothing is saved until Save), and
 * Claude's reading of a submission's evidence, one line per check, which the
 * requester weighs before deciding.
 *
 * Spec 012 S4 (FR-AGT-AUTO-04, -05): "Routine", which the requester turns on
 * for a task with an outcome so the task agent approves it when Claude reads
 * every check as met; the agent's approvals show as "Task agent" in history.
 */

const MAX_CRITERIA = 5;
const DRAFT_POLL_MS = 2_000;
const DRAFT_POLL_FOR_MS = 90_000;
const READING_POLL_MS = 5_000;
const READING_POLL_FOR_MS = 120_000;

const STATUSES: TaskStatus[] = ["open", "waiting", "done", "cancelled"];

type Freq = "none" | "DAILY" | "WEEKLY" | "MONTHLY" | "YEARLY";

const FREQ_LABEL: Record<Freq, string> = {
  none: "Does not repeat",
  DAILY: "Daily",
  WEEKLY: "Weekly on chosen days",
  MONTHLY: "Monthly on a day",
  YEARLY: "Yearly on the due date",
};

const WEEKDAYS: [string, string][] = [
  ["MO", "Mon"],
  ["TU", "Tue"],
  ["WE", "Wed"],
  ["TH", "Thu"],
  ["FR", "Fri"],
  ["SA", "Sat"],
  ["SU", "Sun"],
];

/** The parts of a stored rule, `{}` for none. */
function ruleParts(rule: string | null): Record<string, string> {
  if (!rule) return {};
  return Object.fromEntries(rule.split(";").map((part) => part.split("=") as [string, string]));
}

/** The due date's weekday code, day of the month and month (or Monday, the 1st, January). */
function dueParts(dueOn: string | null): { day: string; monthDay: number; month: number } {
  if (!dueOn) return { day: "MO", monthDay: 1, month: 1 };
  const [y, m, d] = dueOn.split("-").map(Number);
  const weekday = (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7;
  return { day: WEEKDAYS[weekday][0], monthDay: d, month: m };
}

function Repeats({
  task,
  disabled,
  onSave,
}: {
  task: TaskOut;
  disabled: boolean;
  onSave: (recurrence: string | null) => void;
}) {
  const parts = ruleParts(task.recurrence);
  const due = dueParts(task.due_on);
  const [freq, setFreq] = useState<Freq>((parts.FREQ as Freq | undefined) ?? "none");
  const [days, setDays] = useState<string[]>(parts.BYDAY ? parts.BYDAY.split(",") : [due.day]);
  const [monthDay, setMonthDay] = useState(String(parts.BYMONTHDAY ?? due.monthDay));

  const day = Number(monthDay);
  let rule: string | null = null;
  if (freq === "DAILY") rule = "FREQ=DAILY";
  if (freq === "WEEKLY" && days.length > 0)
    rule = `FREQ=WEEKLY;BYDAY=${WEEKDAYS.map(([code]) => code)
      .filter((code) => days.includes(code))
      .join(",")}`;
  if (freq === "MONTHLY" && Number.isInteger(day) && day >= 1 && day <= 31)
    rule = `FREQ=MONTHLY;BYMONTHDAY=${day}`;
  if (freq === "YEARLY" && task.due_on) rule = `FREQ=YEARLY;BYMONTH=${due.month};BYMONTHDAY=${due.monthDay}`;
  const complete = freq === "none" || rule !== null;
  const needsDue = freq !== "none" && !task.due_on;

  return (
    <Field label="Repeats" htmlFor="task-repeats">
      <select
        id="task-repeats"
        className={cn(SELECT_CLASS, "w-full")}
        value={freq}
        disabled={disabled}
        onChange={(e) => setFreq(e.target.value as Freq)}
      >
        {(Object.keys(FREQ_LABEL) as Freq[]).map((f) => (
          <option key={f} value={f}>
            {FREQ_LABEL[f]}
          </option>
        ))}
      </select>
      {freq === "WEEKLY" && (
        <div className="flex flex-wrap gap-1" role="group" aria-label="Days of the week">
          {WEEKDAYS.map(([code, name]) => (
            <Button
              key={code}
              size="xs"
              variant={days.includes(code) ? "default" : "outline"}
              aria-pressed={days.includes(code)}
              disabled={disabled}
              onClick={() =>
                setDays((now) => (now.includes(code) ? now.filter((d) => d !== code) : [...now, code]))
              }
            >
              {name}
            </Button>
          ))}
        </div>
      )}
      {freq === "MONTHLY" && (
        <div className="flex items-center gap-2">
          <Label htmlFor="task-repeats-day" className="text-xs text-muted-foreground">
            Day of the month (1 to 31; a shorter month uses its last day)
          </Label>
          <Input
            id="task-repeats-day"
            type="number"
            inputMode="numeric"
            min={1}
            max={31}
            className="h-8 w-20"
            value={monthDay}
            disabled={disabled}
            onChange={(e) => setMonthDay(e.target.value)}
          />
        </div>
      )}
      {needsDue && <p className="text-xs text-muted-foreground">A recurring task needs a due date.</p>}
      <Button
        size="sm"
        variant="outline"
        disabled={disabled || !complete || needsDue || rule === task.recurrence}
        onClick={() => onSave(rule)}
      >
        Save
      </Button>
    </Field>
  );
}

type NoteFor = "submit" | "send_back" | null;

function Reading({ verdict }: { verdict: TaskVerdict }) {
  return (
    <section aria-labelledby="task-reading" className="space-y-2 rounded-md bg-muted/50 p-2">
      <h4 id="task-reading" className="text-sm font-medium">
        Claude&apos;s reading
      </h4>
      {verdict.status === "queued" && (
        <p role="status" className="text-xs text-muted-foreground">
          Claude is reading the evidence…
        </p>
      )}
      {verdict.status === "done" && (
        <>
          <ul className="space-y-1 text-sm">
            {verdict.results.map((r, i) => (
              <li key={i}>
                <p>{r.criterion}</p>
                <p className="text-xs text-muted-foreground">
                  <span className="font-medium text-foreground">{r.label}</span> · {r.reason}
                </p>
              </li>
            ))}
          </ul>
          <p className="text-xs text-muted-foreground">
            Read by {verdict.model}, {verdict.generated_at ? new Date(verdict.generated_at).toLocaleString() : ""}. You
            decide.
          </p>
        </>
      )}
      {verdict.error && <p className="text-xs text-muted-foreground">{verdict.error}</p>}
    </section>
  );
}

function Outcome({
  task,
  saving,
  onSave,
  onSubmit,
  onApprove,
  onSendBack,
  onFresh,
}: {
  task: TaskDetail;
  saving: boolean;
  onSave: (changes: TaskPatch) => void;
  onSubmit: (note: string) => void;
  onApprove: () => void;
  onSendBack: (note: string) => void;
  onFresh: (task: TaskDetail) => void;
}) {
  const may = task.sign_off.may;
  const [editing, setEditing] = useState(false);
  const [outcome, setOutcome] = useState(task.outcome ?? "");
  const [criteria, setCriteria] = useState<string[]>(task.criteria);
  const [noteFor, setNoteFor] = useState<NoteFor>(null);
  const [note, setNote] = useState("");
  const [draftId, setDraftId] = useState<string | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [draftError, setDraftError] = useState<string | null>(null);
  const reading = task.verdict?.status === "queued";

  // Spec 012 FR-AGT-AI-01: ask for the draft every 2 s, at most 90 s (S3-R1).
  useEffect(() => {
    if (!draftId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();
    async function poll() {
      try {
        const out = await getDraft(task.id, draftId as string);
        if (cancelled) return;
        if (out.status === "queued") {
          if (Date.now() - started >= DRAFT_POLL_FOR_MS) {
            setDrafting(false);
            setDraftError("Claude is taking longer than expected. Try again in a minute.");
            return;
          }
          timer = setTimeout(poll, DRAFT_POLL_MS);
          return;
        }
        setDrafting(false);
        if (out.status === "done") {
          setOutcome(out.outcome ?? "");
          setCriteria(out.criteria);
        } else {
          setDraftError(out.error);
        }
      } catch (err) {
        if (cancelled) return;
        setDrafting(false);
        setDraftError(errorMessage(err));
      }
    }
    poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [draftId, task.id]);

  // Spec 012 FR-AGT-AI-02: while Claude reads the evidence, refetch the task
  // every 5 s, at most 2 minutes.
  useEffect(() => {
    if (!reading) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();
    async function poll() {
      try {
        const out = await getTask(task.id);
        if (cancelled) return;
        if (out.verdict?.status === "queued") {
          if (Date.now() - started < READING_POLL_FOR_MS) timer = setTimeout(poll, READING_POLL_MS);
          return;
        }
        onFresh(out);
      } catch {
        // The reading stays as it is; the task opens fresh next time.
      }
    }
    timer = setTimeout(poll, READING_POLL_MS);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [reading, task.id, onFresh]);

  async function draft() {
    setDraftError(null);
    setDraftId(null);
    setDrafting(true);
    try {
      setDraftId((await draftOutcome(task.id)).draft_id);
    } catch (err) {
      setDrafting(false);
      setDraftError(errorMessage(err));
    }
  }

  function startEditing() {
    setOutcome(task.outcome ?? "");
    setCriteria(task.criteria);
    setEditing(true);
  }

  function saveOutcome() {
    const text = outcome.trim();
    const checks = criteria.map((c) => c.trim()).filter(Boolean);
    onSave(text ? { outcome: text, criteria: checks } : { outcome: null, criteria: [] });
    setEditing(false);
  }

  function sendNote() {
    if (noteFor === "submit") onSubmit(note.trim());
    if (noteFor === "send_back") onSendBack(note.trim());
    setNoteFor(null);
    setNote("");
  }

  const submitted = task.sign_off.submitted_at;
  const requester = task.created_by.name ?? "the person who asked for it";

  return (
    <section aria-labelledby="task-outcome" className="space-y-2 rounded-md border p-3">
      <h3 id="task-outcome" className="text-sm font-medium">
        Outcome
      </h3>

      {!editing && (
        <>
          {task.outcome ? (
            <p className="whitespace-pre-wrap text-sm">{task.outcome}</p>
          ) : (
            <p className="text-xs text-muted-foreground">No outcome. Say what done looks like.</p>
          )}
          {task.criteria.length > 0 && (
            <ul className="list-disc space-y-0.5 pl-5 text-sm">
              {task.criteria.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          )}
          {task.sign_off.needed && (
            <p className="text-xs text-muted-foreground">
              {submitted
                ? `Submitted ${new Date(submitted).toLocaleString()}; waiting for ${requester} to sign it off.`
                : `${requester} signs this off when it is finished.`}
            </p>
          )}
          {task.sign_off.may.set_follow && (
            <div className="flex items-start gap-3">
              <input
                id="task-follow"
                type="checkbox"
                className="mt-1 size-4"
                checked={task.sign_off.follow}
                disabled={saving}
                onChange={(e) => onSave({ follow: e.target.checked })}
              />
              <label htmlFor="task-follow" className="text-sm">
                Agent follows up
              </label>
            </div>
          )}
          {task.sign_off.following && !task.sign_off.may.set_follow && (
            <p className="text-xs text-muted-foreground">The task agent may check in on this task.</p>
          )}
          {task.sign_off.may.set_routine && (
            <div className="flex items-start gap-3">
              <input
                id="task-routine"
                type="checkbox"
                className="mt-1 size-4"
                checked={task.sign_off.routine}
                disabled={saving}
                onChange={(e) => onSave({ routine: e.target.checked })}
              />
              <label htmlFor="task-routine" className="text-sm">
                Routine: the task agent approves it when Claude reads every check as met
              </label>
            </div>
          )}
          {task.sign_off.routine && !task.sign_off.may.set_routine && (
            <p className="text-xs text-muted-foreground">
              Routine: the task agent approves it when Claude reads every check as met
            </p>
          )}
          {may.set_outcome && (
            <Button size="sm" variant="outline" disabled={saving} onClick={startEditing}>
              {task.outcome ? "Change the outcome" : "Add an outcome"}
            </Button>
          )}
        </>
      )}

      {editing && (
        <div className="space-y-2">
          {may.draft && (
            <Button size="sm" variant="outline" disabled={saving || drafting} onClick={draft}>
              Draft with Claude
            </Button>
          )}
          {drafting && (
            <p role="status" className="text-xs text-muted-foreground">
              Claude is drafting…
            </p>
          )}
          {draftError && (
            <p role="alert" className="text-xs text-destructive">
              {draftError}
            </p>
          )}
          <Field label="What done looks like" htmlFor="task-outcome-text">
            <Textarea
              id="task-outcome-text"
              rows={2}
              maxLength={500}
              value={outcome}
              onChange={(e) => setOutcome(e.target.value)}
            />
          </Field>
          <Field label={`Checks (up to ${MAX_CRITERIA})`}>
            <ul className="space-y-1">
              {criteria.map((c, i) => (
                <li key={i} className="flex gap-2">
                  <Input
                    aria-label={`Check ${i + 1}`}
                    maxLength={200}
                    value={c}
                    onChange={(e) => setCriteria((now) => now.map((x, j) => (j === i ? e.target.value : x)))}
                  />
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Remove check ${i + 1}`}
                    onClick={() => setCriteria((now) => now.filter((_, j) => j !== i))}
                  >
                    Remove
                  </Button>
                </li>
              ))}
            </ul>
            {criteria.length < MAX_CRITERIA && (
              <Button size="sm" variant="ghost" onClick={() => setCriteria((now) => [...now, ""])}>
                Add a check
              </Button>
            )}
          </Field>
          <div className="flex gap-2">
            <Button size="sm" disabled={saving || (!outcome.trim() && criteria.some((c) => c.trim()))} onClick={saveOutcome}>
              Save
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </div>
      )}

      {!editing && noteFor === null && (may.submit || may.approve || may.send_back) && (
        <div className="flex flex-wrap gap-2">
          {may.submit && (
            <Button size="sm" disabled={saving} onClick={() => setNoteFor("submit")}>
              Submit for sign-off
            </Button>
          )}
          {may.approve && (
            <Button size="sm" disabled={saving} onClick={onApprove}>
              Approve
            </Button>
          )}
          {may.send_back && (
            <Button size="sm" variant="outline" disabled={saving} onClick={() => setNoteFor("send_back")}>
              Send back
            </Button>
          )}
        </div>
      )}

      {!editing &&
        task.verdict &&
        (task.verdict.status === "queued" || task.verdict.status === "done" || task.verdict.error) && (
          <Reading verdict={task.verdict} />
        )}

      {noteFor && (
        <Field
          label={noteFor === "submit" ? "What you did, and where to see it" : "What is missing"}
          htmlFor="task-sign-off-note"
        >
          <Textarea
            id="task-sign-off-note"
            rows={3}
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="flex gap-2">
            <Button size="sm" disabled={!note.trim() || saving} onClick={sendNote}>
              {noteFor === "submit" ? "Submit" : "Send back"}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setNoteFor(null)}>
              Cancel
            </Button>
          </div>
        </Field>
      )}

      {task.sign_off_notes.length > 0 && (
        <ol className="space-y-2 text-sm">
          {task.sign_off_notes.map((n) => (
            <li key={n.id} className="rounded-md bg-muted/50 p-2">
              <p className="text-xs text-muted-foreground">
                {n.author.name ?? "Someone"} · {new Date(n.created_at).toLocaleString()} ·{" "}
                {n.kind === "evidence" ? "submitted it" : n.kind === "checkin" ? "Check-in" : "sent it back"}
              </p>
              <p className="whitespace-pre-wrap">{n.body}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Field({ label, htmlFor, children }: { label: string; htmlFor?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <Label htmlFor={htmlFor} className="text-xs text-muted-foreground">
        {label}
      </Label>
      {children}
    </div>
  );
}

function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "nothing";
  if (Array.isArray(value)) return value.join(", ") || "nothing";
  if (typeof value === "object") return "title" in value ? String((value as { title: unknown }).title) : "a private task";
  return String(value);
}

export function TaskPanel({
  taskId,
  onOpenChange,
  onChanged,
  onOpenTask,
  projectsHref,
  meId = null,
  delegation = false,
  recurring = false,
}: {
  taskId: string | null;
  onOpenChange: (open: boolean) => void;
  onChanged: (task: TaskOut) => void;
  onOpenTask: (id: string) => void;
  /** Where a project the reader may see opens; none when they have no page. */
  projectsHref?: string;
  /** The reader's own id, to offer Hand back to the assignee only. */
  meId?: string | null;
  /** Phase 2 is switched on for the reader. */
  delegation?: boolean;
  /** Phase 3 is switched on for the reader. */
  recurring?: boolean;
}) {
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [newAssignee, setNewAssignee] = useState<TaskPerson | null>(null);
  const [pickingAssignee, setPickingAssignee] = useState(false);
  const [newLink, setNewLink] = useState<PickedLink | null>(null);
  const [pickingLink, setPickingLink] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [waitingText, setWaitingText] = useState("");
  const [comments, setComments] = useState<TaskComment[]>([]);
  const [comment, setComment] = useState("");
  const [handingBack, setHandingBack] = useState(false);
  const [note, setNote] = useState("");

  useEffect(() => {
    if (!taskId || !delegation) return;
    let cancelled = false;
    getTaskComments(taskId)
      .then((out) => {
        if (!cancelled) setComments(out);
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err));
      });
    return () => {
      cancelled = true;
      setComments([]);
      setComment("");
      setHandingBack(false);
      setNote("");
    };
  }, [taskId, delegation]);

  useEffect(() => {
    if (!taskId) return;
    let cancelled = false;
    getTask(taskId)
      .then((out) => {
        if (cancelled) return;
        setTask(out);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err));
      });
    return () => {
      cancelled = true;
      setTask(null);
      setNewAssignee(null);
      setPickingAssignee(false);
      setNewLink(null);
      setPickingLink(false);
      setWaiting(false);
      setWaitingText("");
    };
  }, [taskId]);

  async function settle(write: () => Promise<TaskOut>) {
    if (!task) return;
    setSaving(true);
    setError(null);
    try {
      const out = await write();
      onChanged(out);
      setTask(await getTask(task.id));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function postComment() {
    if (!task) return;
    setSaving(true);
    setError(null);
    try {
      await addTaskComment(task.id, comment.trim());
      setComment("");
      setComments(await getTaskComments(task.id));
      // A comment by the assignee accepts a New task (FR-TASK-DEL-02).
      const fresh = await getTask(task.id);
      setTask(fresh);
      onChanged(fresh);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function removeComment(id: string) {
    if (!task) return;
    setSaving(true);
    setError(null);
    try {
      await deleteTaskComment(task.id, id);
      setComments(await getTaskComments(task.id));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function handBack() {
    if (!task) return;
    setSaving(true);
    setError(null);
    try {
      // The creator has it again; a personal task is then out of the
      // reader's sight, so the panel closes.
      onChanged(await handBackTask(task.id, note.trim()));
      onOpenChange(false);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  const save = (changes: TaskPatch) =>
    settle(() => updateTask(task!.id, { ...changes, expect_updated_at: task!.updated_at }));

  const edit = Boolean(task?.may.edit);
  const statusOnly = Boolean(task?.may.status_only);
  const mayHandBack =
    delegation && edit && meId !== null && task?.assignee.id === meId && task?.created_by.id !== meId;
  const workspaceId = task?.workspace?.id ?? null;
  const projectId = task && task.project && "id" in task.project ? task.project.id : null;
  const recordHref = (type: keyof typeof OBJECT_PATH, id: string) =>
    task?.workspace ? `/crm/${task.workspace.key}/${OBJECT_PATH[type]}/${id}` : null;

  return (
    <Sheet open={taskId !== null} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>{task?.title ?? "Task"}</SheetTitle>
          <SheetDescription>
            {task ? `${task.status_label}${task.workspace ? ` · ${task.workspace.name}` : ""}` : "Loading…"}
          </SheetDescription>
        </SheetHeader>

        <div className="space-y-4 px-4 pb-6">
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          {task && (
            <>
              <VisibleTo text={task.visible_to} />
              {!edit && !statusOnly && (
                <p className="text-xs text-muted-foreground">You can read this task but not change it.</p>
              )}
              {task.new && (
                <div className="flex items-center gap-2 rounded-md border p-2">
                  <p className="flex-1 text-sm">Someone gave you this task.</p>
                  <Button size="sm" disabled={saving} onClick={() => settle(() => acceptTask(task.id))}>
                    Accept
                  </Button>
                </div>
              )}
              {mayHandBack && !handingBack && (
                <Button variant="outline" size="sm" disabled={saving} onClick={() => setHandingBack(true)}>
                  Hand back to {task.created_by.name ?? "its creator"}
                </Button>
              )}
              {handingBack && (
                <Field label="Note for the hand-back" htmlFor="task-hand-back">
                  <Textarea
                    id="task-hand-back"
                    rows={2}
                    maxLength={2000}
                    placeholder="Why you are handing it back"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                  <div className="flex gap-2">
                    <Button size="sm" disabled={!note.trim() || saving} onClick={handBack}>
                      Hand back
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setHandingBack(false)}>
                      Cancel
                    </Button>
                  </div>
                </Field>
              )}

              {task.checkin && (
                <CheckIn
                  key={`checkin-${task.checkin.id}`}
                  checkin={task.checkin}
                  saving={saving}
                  onAnswer={(a) => settle(() => answerCheckin(task.id, a))}
                />
              )}

              {(task.outcome || task.sign_off.may.set_outcome) && (
                <Outcome
                  key={`outcome-${task.updated_at}`}
                  task={task}
                  saving={saving}
                  onSave={save}
                  onSubmit={(n) => settle(() => submitTask(task.id, n))}
                  onApprove={() => settle(() => completeTask(task.id))}
                  onSendBack={(n) => settle(() => sendBackTask(task.id, n))}
                  onFresh={setTask}
                />
              )}

              <Field label="Title" htmlFor="task-title">
                <Input
                  id="task-title"
                  key={`title-${task.updated_at}`}
                  defaultValue={task.title}
                  disabled={!edit || saving}
                  onBlur={(e) => {
                    const title = e.target.value.trim();
                    if (title && title !== task.title) save({ title });
                  }}
                />
              </Field>

              <Field label="Notes" htmlFor="task-notes">
                <Textarea
                  id="task-notes"
                  key={`notes-${task.updated_at}`}
                  rows={4}
                  defaultValue={task.notes ?? ""}
                  disabled={!edit || saving}
                  onBlur={(e) => {
                    const notes = e.target.value;
                    if (notes !== (task.notes ?? "")) save({ notes: notes || null });
                  }}
                />
              </Field>

              <div className="grid grid-cols-2 gap-3">
                <Field label="Status" htmlFor="task-status">
                  <select
                    id="task-status"
                    className={cn(SELECT_CLASS, "w-full")}
                    value={waiting ? "waiting" : task.status}
                    disabled={(!edit && !statusOnly) || saving}
                    onChange={(e) => {
                      const status = e.target.value as TaskStatus;
                      // Waiting needs who or what first.
                      if (status === "waiting") return setWaiting(true);
                      setWaiting(false);
                      save({ status });
                    }}
                  >
                    {STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {task.status === s ? task.status_label : STATUS_LABEL[s]}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Priority" htmlFor="task-priority">
                  <select
                    id="task-priority"
                    className={cn(SELECT_CLASS, "w-full")}
                    value={task.priority}
                    disabled={!edit || saving}
                    onChange={(e) => save({ priority: e.target.value as TaskPriority })}
                  >
                    {PRIORITIES.map((p) => (
                      <option key={p} value={p}>
                        {PRIORITY_LABEL[p]}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Due date" htmlFor="task-due">
                  <Input
                    id="task-due"
                    type="date"
                    key={`due-${task.updated_at}`}
                    defaultValue={task.due_on ?? ""}
                    disabled={!edit || saving}
                    onBlur={(e) => {
                      const due = e.target.value || null;
                      if (due !== task.due_on) save({ due_on: due });
                    }}
                  />
                </Field>
                <Field label="Bucket" htmlFor="task-bucket">
                  <select
                    id="task-bucket"
                    className={cn(SELECT_CLASS, "w-full")}
                    value={task.bucket ?? ""}
                    disabled={!edit || saving || task.bucket === null}
                    onChange={(e) => save({ bucket: e.target.value as TaskBucket })}
                  >
                    {task.bucket === null && <option value="">None</option>}
                    {SECTIONS.map((b) => (
                      <option key={b} value={b}>
                        {task.bucket === b && task.bucket_label ? task.bucket_label : BUCKET_LABEL[b]}
                      </option>
                    ))}
                  </select>
                </Field>
              </div>
              {recurring && (
                <Repeats
                  key={`repeats-${task.updated_at}`}
                  task={task}
                  disabled={!edit || saving}
                  onSave={(recurrence) => save({ recurrence })}
                />
              )}
              {(task.due_on || task.days_overdue > 0) && (
                <p className="text-xs text-muted-foreground">
                  {task.due_on && `Due ${dueText(task.due_on)}`}
                  {overdueText(task.days_overdue) && (
                    <span className="ml-2 font-medium text-destructive">{overdueText(task.days_overdue)}</span>
                  )}
                </p>
              )}

              {(waiting || task.status === "waiting") && (
                <Field label="Waiting on" htmlFor="task-waiting">
                  {task.status === "waiting" && !waiting ? (
                    <p className="text-sm">{task.waiting_on?.label ?? "Someone"}</p>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex gap-2">
                        <Input
                          id="task-waiting"
                          placeholder="Who or what"
                          value={waitingText}
                          onChange={(e) => setWaitingText(e.target.value)}
                        />
                        <Button
                          size="sm"
                          disabled={!waitingText.trim() || saving}
                          onClick={() => {
                            setWaiting(false);
                            save({ status: "waiting", waiting_on_text: waitingText.trim() });
                          }}
                        >
                          Save
                        </Button>
                      </div>
                      {edit && (
                        <PersonPicker
                          label="Waiting on a person"
                          workspaceId={workspaceId}
                          projectId={workspaceId ? null : projectId}
                          onPick={(p) => {
                            setWaiting(false);
                            save({ status: "waiting", waiting_on_id: p.id });
                          }}
                        />
                      )}
                    </div>
                  )}
                </Field>
              )}

              <Field label="Tags" htmlFor="task-tags">
                <Input
                  id="task-tags"
                  key={`tags-${task.updated_at}`}
                  placeholder="Separate tags with commas"
                  defaultValue={task.tags.join(", ")}
                  disabled={!edit || saving}
                  onBlur={(e) => {
                    const tags = e.target.value
                      .split(",")
                      .map((t) => t.trim().replace(/^#/, ""))
                      .filter(Boolean);
                    if (tags.join(",") !== task.tags.join(",")) save({ tags });
                  }}
                />
              </Field>

              <Field label="Assignee">
                <div className="flex items-center gap-2 text-sm">
                  <span>{task.assignee.name ?? "Someone"}</span>
                  {edit && !newAssignee && (
                    <Button variant="ghost" size="xs" onClick={() => setPickingAssignee((p) => !p)}>
                      Change
                    </Button>
                  )}
                </div>
                {pickingAssignee && !newAssignee && (
                  <PersonPicker
                    label="New assignee"
                    workspaceId={workspaceId}
                    projectId={workspaceId ? null : projectId}
                    onPick={(p) => {
                      setNewAssignee(p);
                      setPickingAssignee(false);
                    }}
                  />
                )}
                {newAssignee && (
                  <div className="space-y-2 rounded-md border p-2">
                    <p className="text-sm">Give it to {newAssignee.display_name}?</p>
                    <VisibleTo
                      draft={{
                        assignee_id: newAssignee.id,
                        links: [
                          ...task.links.map((l) => ({ record_type: l.record_type, record_id: l.record_id })),
                          ...(projectId ? [{ record_type: "tva_project" as const, record_id: projectId }] : []),
                        ],
                      }}
                    />
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        disabled={saving}
                        onClick={() => {
                          const id = newAssignee.id;
                          setNewAssignee(null);
                          save({ assignee_id: id });
                        }}
                      >
                        Save
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setNewAssignee(null)}>
                        Cancel
                      </Button>
                    </div>
                  </div>
                )}
              </Field>

              <Field label="Created by">
                <p className="text-sm">{task.created_by.name ?? "Someone"}</p>
              </Field>

              {task.category && (
                <Field label="Category">
                  <p className="text-sm">{task.category.label ?? "A category"}</p>
                </Field>
              )}

              <Field label="Links">
                <ul className="space-y-1 text-sm">
                  {task.links.length === 0 && !task.project && (
                    <li className="text-xs text-muted-foreground">No links.</li>
                  )}
                  {task.links.map((link) => {
                    const href = recordHref(link.record_type, link.record_id);
                    return (
                      <li key={link.id} className="flex items-center gap-2">
                        <span className="text-xs text-muted-foreground">{LINK_TYPE_LABEL[link.record_type]}</span>
                        {href ? (
                          <Link href={href} className={cn("hover:underline", FOCUS_CLASS)}>
                            {link.name ?? "A record"}
                          </Link>
                        ) : (
                          <span>{link.name ?? "A record"}</span>
                        )}
                        {edit && (
                          <Button
                            variant="ghost"
                            size="xs"
                            aria-label={`Remove the link to ${link.name ?? "this record"}`}
                            disabled={saving}
                            onClick={() => settle(() => removeTaskLink(task.id, link.id))}
                          >
                            Remove
                          </Button>
                        )}
                      </li>
                    );
                  })}
                  {task.project && (
                    <li className="flex items-center gap-2">
                      <span className="text-xs text-muted-foreground">Project</span>
                      {projectId && projectsHref ? (
                        <Link href={projectsHref} className={cn("hover:underline", FOCUS_CLASS)}>
                          {task.project.name}
                        </Link>
                      ) : (
                        <span>{task.project.name}</span>
                      )}
                      {edit && projectId && (
                        <Button
                          variant="ghost"
                          size="xs"
                          aria-label={`Remove the link to ${task.project.name}`}
                          disabled={saving}
                          onClick={() => settle(() => removeTaskLink(task.id, projectId))}
                        >
                          Remove
                        </Button>
                      )}
                    </li>
                  )}
                </ul>
                {edit && !newLink && (
                  <Button variant="ghost" size="xs" onClick={() => setPickingLink((p) => !p)}>
                    Add a link
                  </Button>
                )}
                {pickingLink && !newLink && (
                  <LinkPicker
                    label="Link a record or project"
                    onPick={(picked) => {
                      setNewLink(picked);
                      setPickingLink(false);
                    }}
                  />
                )}
                {newLink && (
                  <div className="space-y-2 rounded-md border p-2">
                    <p className="text-sm">Link {newLink.name}?</p>
                    <VisibleTo
                      draft={{
                        assignee_id: task.assignee.id,
                        links: [
                          ...task.links.map((l) => ({ record_type: l.record_type, record_id: l.record_id })),
                          ...(projectId ? [{ record_type: "tva_project" as const, record_id: projectId }] : []),
                          { record_type: newLink.record_type, record_id: newLink.record_id },
                        ],
                      }}
                    />
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        disabled={saving}
                        onClick={() => {
                          const { record_type, record_id } = newLink;
                          setNewLink(null);
                          settle(() => addTaskLink(task.id, { record_type, record_id }));
                        }}
                      >
                        Save
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setNewLink(null)}>
                        Cancel
                      </Button>
                    </div>
                  </div>
                )}
              </Field>

              {task.parent && (
                <Field label="Part of">
                  {"id" in task.parent ? (
                    <button
                      type="button"
                      className={cn("text-left text-sm hover:underline", FOCUS_CLASS)}
                      onClick={() => onOpenTask((task.parent as { id: string }).id)}
                    >
                      {task.parent.title}
                    </button>
                  ) : (
                    <p className="text-sm text-muted-foreground">A private task</p>
                  )}
                </Field>
              )}

              {task.subtasks.length > 0 && (
                <Field label="Subtasks">
                  <ul className="space-y-1">
                    {task.subtasks.map((sub) => (
                      <li key={sub.id} className="flex items-center gap-2 text-sm">
                        <button
                          type="button"
                          className={cn("text-left hover:underline", FOCUS_CLASS)}
                          onClick={() => onOpenTask(sub.id)}
                        >
                          {sub.title}
                        </button>
                        <span className="text-xs text-muted-foreground">{sub.status_label}</span>
                      </li>
                    ))}
                  </ul>
                </Field>
              )}

              {delegation && (
                <Field label="Comments" htmlFor="task-comment">
                  {comments.length === 0 ? (
                    <p className="text-xs text-muted-foreground">No comments.</p>
                  ) : (
                    <ol className="space-y-2 text-sm">
                      {comments.map((c) => (
                        <li key={c.id} className="rounded-md border p-2">
                          <p className="text-xs text-muted-foreground">
                            {c.author.name ?? "Someone"} · {new Date(c.created_at).toLocaleString()}
                            {c.kind === "hand_back" && " · handed it back"}
                            {c.kind === "evidence" && " · submitted it"}
                            {c.kind === "sent_back" && " · sent it back"}
                            {c.kind === "checkin" && " · Check-in"}
                          </p>
                          <p className="whitespace-pre-wrap">{c.body}</p>
                          {c.may_delete && (
                            <Button
                              variant="ghost"
                              size="xs"
                              aria-label="Delete your comment"
                              disabled={saving}
                              onClick={() => removeComment(c.id)}
                            >
                              Delete
                            </Button>
                          )}
                        </li>
                      ))}
                    </ol>
                  )}
                  {(edit || statusOnly) && (
                    <div className="space-y-2">
                      <Textarea
                        id="task-comment"
                        rows={2}
                        maxLength={2000}
                        placeholder="Add a comment"
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                      />
                      <Button size="sm" disabled={!comment.trim() || saving} onClick={postComment}>
                        Comment
                      </Button>
                    </div>
                  )}
                </Field>
              )}

              <Field label="History">
                {task.history.length === 0 ? (
                  <p className="text-xs text-muted-foreground">Nothing to show.</p>
                ) : (
                  <ol className="space-y-1.5 text-xs">
                    {task.history.map((entry, i) => (
                      <li key={`${entry.at}-${i}`}>
                        <span className="text-muted-foreground">
                          {new Date(entry.at).toLocaleString()} ·{" "}
                          {entry.actor_kind === "agent" ? "Task agent" : (entry.actor_name ?? "The system")} ·{" "}
                        </span>
                        {entry.action}
                        {entry.changes.map((c) => (
                          <span key={c.field} className="block pl-3 text-muted-foreground">
                            {c.field.replace(/_/g, " ")}: {shown(c.before)} → {shown(c.after)}
                          </span>
                        ))}
                      </li>
                    ))}
                  </ol>
                )}
              </Field>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
