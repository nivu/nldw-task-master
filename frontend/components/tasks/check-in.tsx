"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { TaskCheckin, TaskCheckinIn } from "@/lib/api/task-types";

/**
 * The task agent's check-in — spec 012 FR-AGT-FOL-11, plan §12.11.
 *
 * Shown in the task panel to the person it was asked of while it is open.
 * The three answers of the daily message: On track at once; Blocked with
 * what is in the way; Need more time with the date needed and an optional
 * note. The task itself is unchanged; the answer is kept as a comment.
 */

type Asking = "blocked" | "more_time" | null;

/** The reader's own date `days` from today, YYYY-MM-DD. */
function dayFromToday(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function CheckIn({
  checkin,
  saving,
  onAnswer,
}: {
  checkin: TaskCheckin;
  saving: boolean;
  onAnswer: (answer: TaskCheckinIn) => void;
}) {
  const [asking, setAsking] = useState<Asking>(null);
  const [note, setNote] = useState("");
  const [dueOn, setDueOn] = useState("");
  const [error, setError] = useState<string | null>(null);

  function send() {
    const text = note.trim();
    if (asking === "blocked") {
      if (!text) return setError("Say what is in the way.");
      onAnswer({ answer: "blocked", note: text });
    }
    if (asking === "more_time") {
      if (!dueOn) return setError("Pick the date you need.");
      onAnswer({ answer: "more_time", due_on: dueOn, note: text || null });
    }
  }

  function ask(next: Asking) {
    setAsking(next);
    setError(null);
  }

  return (
    <section aria-labelledby="task-checkin" className="space-y-2 rounded-md border p-3">
      <h3 id="task-checkin" className="text-sm font-medium">
        The task agent asks: how is this going?
      </h3>
      <p className="text-xs text-muted-foreground">{checkin.why}</p>

      {asking === null && (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={saving} onClick={() => onAnswer({ answer: "on_track" })}>
            On track
          </Button>
          <Button size="sm" variant="outline" disabled={saving} onClick={() => ask("blocked")}>
            Blocked
          </Button>
          <Button size="sm" variant="outline" disabled={saving} onClick={() => ask("more_time")}>
            Need more time
          </Button>
        </div>
      )}

      {asking === "more_time" && (
        <div className="space-y-1">
          <Label htmlFor="task-checkin-due" className="text-xs text-muted-foreground">
            The date you need
          </Label>
          <Input
            id="task-checkin-due"
            type="date"
            required
            min={dayFromToday(1)}
            max={dayFromToday(90)}
            value={dueOn}
            onChange={(e) => setDueOn(e.target.value)}
          />
        </div>
      )}

      {asking !== null && (
        <div className="space-y-1">
          <Label htmlFor="task-checkin-note" className="text-xs text-muted-foreground">
            {asking === "blocked" ? "What is in the way?" : "Anything to add?"}
          </Label>
          <Textarea
            id="task-checkin-note"
            rows={2}
            maxLength={500}
            required={asking === "blocked"}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="flex gap-2">
            <Button size="sm" disabled={saving} onClick={send}>
              Send
            </Button>
            <Button size="sm" variant="ghost" onClick={() => ask(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </section>
  );
}
