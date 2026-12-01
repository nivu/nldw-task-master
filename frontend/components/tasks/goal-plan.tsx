"use client";

import { useEffect, useState } from "react";

import { PersonPicker } from "@/components/tasks/person-picker";
import { TASK_CREATED_EVENT } from "@/components/tasks/quick-add";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { TaskGoal, TaskGoalCandidate, TaskGoalDraftIn } from "@/lib/api/task-types";
import { errorMessage } from "@/lib/api/portal";
import { confirmGoalCandidate, createGoal, dropGoalCandidate, getGoal } from "@/lib/api/tasks";

const GOAL_MAX = 1000;
const MAX_CRITERIA = 5;
const POLL_MS = 2000;
const POLL_FOR_MS = 120_000;

type Edit = TaskGoalDraftIn & { assignee_name: string | null };

/**
 * Plan a goal — spec 012 FR-AGT-AUTO-02; plan §14.8.
 *
 * The reader types a goal and asks for proposals; Claude breaks it into at
 * most eight tasks in the background, and the page asks for them every 2
 * seconds for at most two minutes. Each proposal is confirmed as written,
 * edited first (title, outcome, up to five checks, assignee, due date) or
 * dropped. Nothing is saved before a confirm; a confirmed proposal becomes a
 * task the reader asked for, with its outcome.
 */
export function GoalPlan() {
  const [goal, setGoal] = useState("");
  const [goalId, setGoalId] = useState<string | null>(null);
  const [plan, setPlan] = useState<TaskGoal | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<number, Edit>>({});
  const [acting, setActing] = useState<number | null>(null);

  // Ask for the proposals every 2 s until they are no longer queued, at most 120 s.
  useEffect(() => {
    if (!goalId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();
    async function poll() {
      try {
        const out = await getGoal(goalId as string);
        if (cancelled) return;
        if (out.status === "queued") {
          if (Date.now() - started >= POLL_FOR_MS) {
            setWaiting(false);
            setError("The proposals are taking longer than expected. Try again in a minute.");
            return;
          }
          timer = setTimeout(poll, POLL_MS);
          return;
        }
        setPlan(out);
        setWaiting(false);
      } catch (err) {
        if (cancelled) return;
        setWaiting(false);
        setError(errorMessage(err));
      }
    }
    poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [goalId]);

  async function propose() {
    setError(null);
    setPlan(null);
    setEdits({});
    setGoalId(null);
    setWaiting(true);
    try {
      setGoalId((await createGoal(goal.trim())).goal_id);
    } catch (err) {
      setWaiting(false);
      setError(errorMessage(err));
    }
  }

  function handled(index: number) {
    setPlan((p) =>
      p ? { ...p, candidates: p.candidates.map((c) => (c.index === index ? { ...c, handled: true } : c)) } : p
    );
  }

  async function confirm(c: TaskGoalCandidate) {
    if (!goalId) return;
    const edit = edits[c.index];
    setActing(c.index);
    setError(null);
    try {
      const draft = edit
        ? {
            title: edit.title,
            outcome: edit.outcome,
            criteria: edit.criteria.map((x) => x.trim()).filter(Boolean),
            assignee_id: edit.assignee_id,
            due_on: edit.due_on || null,
          }
        : undefined;
      const saved = await confirmGoalCandidate(goalId, c.index, draft);
      window.dispatchEvent(new CustomEvent(TASK_CREATED_EVENT, { detail: saved }));
      handled(c.index);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setActing(null);
    }
  }

  async function drop(c: TaskGoalCandidate) {
    if (!goalId) return;
    setActing(c.index);
    setError(null);
    try {
      await dropGoalCandidate(goalId, c.index);
      handled(c.index);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setActing(null);
    }
  }

  function startEdit(c: TaskGoalCandidate) {
    setEdits((e) => ({
      ...e,
      [c.index]: {
        title: c.title,
        outcome: c.outcome,
        criteria: c.criteria,
        assignee_id: c.assignee?.id ?? null,
        assignee_name: c.assignee?.name ?? null,
        due_on: null,
      },
    }));
  }

  function change(index: number, values: Partial<Edit>) {
    setEdits((all) => ({ ...all, [index]: { ...all[index], ...values } }));
  }

  const open = plan?.candidates.filter((c) => !c.handled) ?? [];

  return (
    <section className="space-y-3 rounded-lg border p-3" data-testid="goal-plan">
      <h2 className="text-sm font-medium">Plan a goal</h2>
      <Textarea
        aria-label="Goal"
        placeholder="What do you want to be true? Claude proposes tasks for it."
        maxLength={GOAL_MAX}
        value={goal}
        disabled={waiting}
        onChange={(e) => setGoal(e.target.value)}
      />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={propose} disabled={waiting || !goal.trim()}>
          Propose tasks
        </Button>
        <span className="text-xs text-muted-foreground" aria-live="polite">
          {waiting && "Claude is reading the goal…"}
        </span>
      </div>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {plan && (plan.status === "failed" || plan.status === "skipped") && plan.error && (
        <p role="alert" className="text-sm text-destructive">
          {plan.error}
        </p>
      )}
      {plan && (plan.status === "ready" || plan.status === "closed") && open.length === 0 && (
        <p className="text-sm text-muted-foreground">Every proposal is confirmed or dropped.</p>
      )}

      {open.length > 0 && (
        <ul className="space-y-2">
          {open.map((c) => {
            const edit = edits[c.index];
            return (
              <li key={c.index} className="space-y-2 rounded-md border p-2 text-sm">
                {!edit && (
                  <>
                    <p className="break-words font-medium">{c.title}</p>
                    <p className="whitespace-pre-wrap text-xs">{c.outcome}</p>
                    {c.criteria.length > 0 && (
                      <ul className="list-disc space-y-0.5 pl-5 text-xs">
                        {c.criteria.map((x) => (
                          <li key={x}>{x}</li>
                        ))}
                      </ul>
                    )}
                    <p className="text-xs text-muted-foreground">
                      {c.assignee ? `For ${c.assignee.name}` : "For you"}
                    </p>
                  </>
                )}

                {edit && (
                  <div className="space-y-2">
                    <Input
                      aria-label="Title"
                      maxLength={200}
                      value={edit.title}
                      onChange={(e) => change(c.index, { title: e.target.value })}
                    />
                    <Textarea
                      aria-label="Outcome"
                      maxLength={500}
                      value={edit.outcome}
                      onChange={(e) => change(c.index, { outcome: e.target.value })}
                    />
                    {edit.criteria.map((x, i) => (
                      <div key={i} className="flex items-center gap-2">
                        <Input
                          aria-label={`Check ${i + 1}`}
                          maxLength={200}
                          className="h-8 min-w-0 flex-1"
                          value={x}
                          onChange={(e) =>
                            change(c.index, {
                              criteria: edit.criteria.map((y, j) => (j === i ? e.target.value : y)),
                            })
                          }
                        />
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => change(c.index, { criteria: edit.criteria.filter((_, j) => j !== i) })}
                        >
                          Remove
                        </Button>
                      </div>
                    ))}
                    {edit.criteria.length < MAX_CRITERIA && (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => change(c.index, { criteria: [...edit.criteria, ""] })}
                      >
                        Add a check
                      </Button>
                    )}
                    <p className="text-xs text-muted-foreground">
                      {edit.assignee_name ? `For ${edit.assignee_name}` : "For you"}
                      {edit.assignee_id && (
                        <Button
                          size="xs"
                          variant="ghost"
                          className="ml-2"
                          onClick={() => change(c.index, { assignee_id: null, assignee_name: null })}
                        >
                          Keep it myself
                        </Button>
                      )}
                    </p>
                    <PersonPicker
                      label="Assignee"
                      onPick={(p) => change(c.index, { assignee_id: p.id, assignee_name: p.display_name })}
                    />
                    <Input
                      type="date"
                      aria-label="Due date"
                      className="h-8 w-40"
                      value={edit.due_on ?? ""}
                      onChange={(e) => change(c.index, { due_on: e.target.value || null })}
                    />
                  </div>
                )}

                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    onClick={() => confirm(c)}
                    disabled={acting !== null || (edit && (!edit.title.trim() || !edit.outcome.trim()))}
                  >
                    Confirm
                  </Button>
                  {!edit && (
                    <Button size="sm" variant="outline" onClick={() => startEdit(c)} disabled={acting !== null}>
                      Edit
                    </Button>
                  )}
                  <Button size="sm" variant="ghost" onClick={() => drop(c)} disabled={acting !== null}>
                    Drop
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
