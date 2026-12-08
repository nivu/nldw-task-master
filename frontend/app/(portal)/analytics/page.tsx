"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertTriangle, ChevronLeft, ChevronRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { formatMoney } from "@/components/portal/projects-panel";
import { useYearFrame, YearFrameControl, type YearFrame } from "@/components/shared/year-frame";
import { ProjectTasks } from "@/components/tasks/project-tasks";
import { BarsByMonth, LinesByPerson, MoneyByMonth, ProgressBars, StackedByMonth } from "@/components/shared/charts";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  getAnalyticsProjects,
  getBench,
  getCategoryEffort,
  getCoverage,
  getHiring,
  getProjectHealth,
  getProjectsHealth,
  getUtilisation,
  getCurrentWork,
  getForecast,
  getInvoices,
  getMe,
  getPeopleFinancials,
  getPnl,
  getProjectEffort,
  getProjectFinancials,
  getTimeline,
} from "@/lib/api/portal";
import type {
  Bench,
  CategoryEffort,
  Coverage,
  Hiring,
  ProjectHealth,
  Utilisation,
  CurrentWork,
  Forecast,
  Invoices,
  InvoiceStatus,
  PeopleFinancials,
  Pnl,
  PnlCell,
  Project,
  ProjectEffort,
  ProjectFinancials,
  Timeline,
} from "@/lib/api/types";
import {
  INVOICE_STATUSES,
  INVOICE_STATUS_LABEL,
  PROJECT_CATEGORIES,
  PROJECT_CATEGORY_LABEL,
} from "@/lib/api/types";
import { useAsync } from "@/lib/use-async";
import { cn } from "@/lib/utils";
import { isoDate, isoMonth } from "@/lib/dates";

/**
 * Effort analytics — spec 002 §5.4.
 *
 * Two things govern this page and both are easy to lose while making it
 * prettier.
 *
 * FR-ANALYTICS-05: coverage comes FIRST, above every effort total. A total
 * computed over a partly-filled timesheet is not imprecise, it is biased low,
 * and it gets quoted in a budget conversation as though it were complete.
 * Putting it last would make it decoration.
 *
 * Spec 002 §10: project totals, never person leaderboards. The same data
 * answers "this project needed more people than we budgeted" and "this person
 * logged fewer hours than that one", and the second reading arrives for free
 * unless the page actively declines to serve it. Nothing here ranks people or
 * sorts them by hours.
 *
 * Spec 003 adds two tabs for the manager tier only — Money and Resources.
 * They are rendered on a capability the server handed us and every call
 * behind them is guarded again server-side (FR-FIN-07): a lead who edits the
 * DOM to reveal the tab gets a refusal, not a number.
 */
/** Spec 005 FR-PNL-04 — project lists group by category, in fixed order. */
function byCategory<T extends { category?: Project["category"] }>(items: T[]) {
  return PROJECT_CATEGORIES.map((category) => ({
    category,
    label: PROJECT_CATEGORY_LABEL[category],
    items: items.filter((i) => (i.category ?? "client") === category),
  })).filter((g) => g.items.length > 0);
}

export default function AnalyticsPage() {
  const [projectId, setProjectId] = useState<string | null>(null);

  const { data, error } = useAsync<{
    projects: Project[];
    coverage: Coverage;
    forecast: Forecast;
    current: CurrentWork[];
    financials: boolean;
    health: Record<string, "green" | "amber" | "red">;
    /** Spec 008 FR-TASK-VIEW-03 — the project task panel is phase 2. */
    tasksLevel: number;
    meId: string;
  }>(async () => {
    const [projects, coverage, forecast, current, me] = await Promise.all([
      getAnalyticsProjects(),
      getCoverage(),
      getForecast(),
      getCurrentWork(7),
      getMe(),
    ]);
    // Spec 006 FR-HEALTH — a colour per project for the manager tier.
    const health: Record<string, "green" | "amber" | "red"> = {};
    const financials = me.account_type === "staff" && me.capabilities.financials;
    if (financials) {
      for (const h of await getProjectsHealth()) health[h.project_id] = h.overall;
    }
    return {
      projects,
      coverage,
      forecast,
      current,
      financials,
      health,
      tasksLevel: me.tasks.level,
      meId: me.id,
    };
  }, []);

  if (error) {
    return (
      <div role="alert" className="rounded-md bg-destructive/10 p-4 text-sm text-destructive">
        {error}
      </div>
    );
  }
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  return (
    <div className="space-y-5">
      <h1 className="font-heading text-lg font-semibold">Analytics</h1>

      <CoverageBanner coverage={data.coverage} />

      <Tabs defaultValue="projects">
        {/* Scrolls sideways on a phone rather than overlapping (NFR-01). */}
        <TabsList className="max-w-full overflow-x-auto">
          <TabsTrigger value="projects">Projects</TabsTrigger>
          <TabsTrigger value="current">Right now</TabsTrigger>
          <TabsTrigger value="forecast">Forecast</TabsTrigger>
          <TabsTrigger value="coverage">Coverage</TabsTrigger>
          <TabsTrigger value="utilisation">Utilisation</TabsTrigger>
          <TabsTrigger value="categories">Categories</TabsTrigger>
          {data.financials && <TabsTrigger value="resources">Resources</TabsTrigger>}
          {data.financials && <TabsTrigger value="bench">Bench</TabsTrigger>}
          {data.financials && <TabsTrigger value="money">Money</TabsTrigger>}
        </TabsList>

        <TabsContent value="projects" className="space-y-3 pt-4">
          {projectId ? (
            <ProjectDetail
              projectId={projectId}
              financials={data.financials}
              onBack={() => setProjectId(null)}
              tasks={data.tasksLevel >= 2}
              meId={data.meId}
            />
          ) : (
            <Card>
              <CardContent className="divide-y p-0">
                {data.projects.length === 0 && (
                  <p className="p-4 text-sm text-muted-foreground">
                    No projects yet. A lead, manager or admin adds them under Projects.
                  </p>
                )}
                {byCategory(data.projects).map((group) => (
                  <div key={group.category} className="divide-y">
                    <p className="bg-muted/40 px-3 py-2 text-xs font-semibold text-muted-foreground">
                      {group.label}
                    </p>
                    {group.items.map((project) => (
                      <button
                        key={project.id}
                        onClick={() => setProjectId(project.id)}
                        className="flex w-full items-center gap-3 p-3 text-left hover:bg-muted/60"
                      >
                        <span className="flex-1">
                          <span className="text-sm font-medium">{project.name}</span>
                          {project.client && (
                            <span className="block text-xs text-muted-foreground">{project.client}</span>
                          )}
                          {/* Spec 002 FR-PROJ-07 */}
                          {project.lead_name && (
                            <span className="block text-xs text-muted-foreground">
                              Lead: {project.lead_name}
                            </span>
                          )}
                        </span>
                        {project.is_archived && <Badge variant="outline">archived</Badge>}
                        {data.health[project.id] && <RagDot colour={data.health[project.id]} />}
                        <span className="tabular-nums text-sm">{project.logged_hours}h</span>
                      </button>
                    ))}
                  </div>
                ))}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        <TabsContent value="current" className="space-y-3 pt-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">The last seven days</CardTitle>
              <CardDescription>
                What people have actually been working on — from logged hours, not
                from what they were allocated to.
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y p-0">
              {data.current.map((person) => (
                <div key={person.user_id} className="space-y-1 p-3">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium">{person.display_name}</span>
                    <span className="ml-auto tabular-nums text-sm text-muted-foreground">
                      {person.total}h
                    </span>
                  </div>
                  {person.projects.length === 0 ? (
                    <p className="text-xs text-muted-foreground">Nothing logged.</p>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      {person.projects.map((p) => `${p.project_name} (${p.hours}h)`).join(" · ")}
                    </p>
                  )}
                  {person.latest_note && (
                    <p className="text-xs italic text-muted-foreground">
                      &ldquo;{person.latest_note}&rdquo;
                    </p>
                  )}
                </div>
              ))}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="forecast" className="space-y-3 pt-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Capacity from allocations</CardTitle>
              <CardDescription>
                The next 90 days, excluding weekends, declared holidays and approved
                leave. A forecast over raw calendar days would say a team has
                capacity it does not have.
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y p-0">
              {data.forecast.projects.length === 0 && (
                <p className="p-4 text-sm text-muted-foreground">
                  Nobody is allocated to anything yet.
                </p>
              )}
              {data.forecast.projects.length > 0 && (
                <div className="p-4">
                  <ProgressBars
                    rows={data.forecast.projects.map((p, i) => ({
                      name: p.tentative ? `${p.project_name} (tentative)` : p.project_name,
                      value: Number(p.capacity_hours),
                      max: null,
                      colour: ["#0ea5e9", "#10b981", "#8b5cf6", "#f59e0b", "#f43f5e", "#14b8a6"][i % 6],
                    }))}
                    formatValue={(v) => `${v}h`}
                  />
                </div>
              )}
              {data.forecast.projects.map((project) => (
                <div key={project.project_id} className="space-y-1 p-3">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium">{project.project_name}</span>
                    {/* Spec 002 FR-PROJ-08 — pipeline, not yet won. */}
                    {project.tentative && (
                      <Badge variant="outline" className="border-dashed">
                        tentative
                      </Badge>
                    )}
                    <span className="ml-auto tabular-nums text-sm">
                      {project.capacity_hours}h
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {project.people
                      .map((p) => `${p.display_name} @${p.percent}% → ${p.hours}h`)
                      .join(" · ")}
                  </p>
                </div>
              ))}
            </CardContent>
          </Card>

          {/* Spec 007 FR-CRM-CHG-17 — supply against demand per week, from the
              capacity service the CRM capacity check also reads. */}
          {data.forecast.weeks.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Supply and demand by week</CardTitle>
                <CardDescription>
                  Supply is everyone&apos;s contracted hours less holidays and leave.
                  Released allocations and archived projects are not counted.
                </CardDescription>
              </CardHeader>
              <CardContent className="overflow-x-auto p-0">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b text-left text-xs text-muted-foreground">
                      <th className="p-3 font-medium">Week of</th>
                      <th className="p-3 text-right font-medium">Supply</th>
                      <th className="p-3 text-right font-medium">Confirmed</th>
                      <th className="p-3 text-right font-medium">Tentative</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {data.forecast.weeks.map((week) => (
                      <tr key={week.week_start}>
                        <td className="whitespace-nowrap p-3">{week.week_start}</td>
                        <td className="p-3 text-right tabular-nums">{week.supply_hours}h</td>
                        <td
                          className={cn(
                            "p-3 text-right tabular-nums",
                            Number(week.confirmed_hours) > Number(week.supply_hours) &&
                              "font-medium text-amber-700 dark:text-amber-400"
                          )}
                        >
                          {week.confirmed_hours}h
                        </td>
                        <td className="p-3 text-right tabular-nums text-muted-foreground">
                          {week.tentative_hours}h
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          )}

          {/* FR-ALLOC-04 — surfaced, not forbidden. */}
          {data.forecast.over_allocated.length > 0 && (
            <Card className="border-amber-300 dark:border-amber-800">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <AlertTriangle className="size-4 text-amber-600" />
                  Promised to more work than exists
                </CardTitle>
              </CardHeader>
              <CardContent className="divide-y p-0">
                {data.forecast.over_allocated.map((person) => (
                  <div key={person.user_id} className="p-3 text-sm">
                    <span className="font-medium">{person.display_name}</span>
                    <span className="text-muted-foreground">
                      {" "}
                      — {person.days} day{person.days === 1 ? "" : "s"} from {person.first} to{" "}
                      {person.last}, peaking at {person.peak_percent}%
                    </span>
                  </div>
                ))}
              </CardContent>
            </Card>
          )}

          {/* FR-PROJ-08 — who the pipeline would over-commit if it were won. */}
          {(() => {
            const confirmed = new Set(data.forecast.over_allocated.map((p) => p.user_id));
            const extra = data.forecast.over_with_tentative.filter(
              (p) => !confirmed.has(p.user_id)
            );
            if (extra.length === 0) return null;
            return (
              <Card className="border-dashed">
                <CardHeader>
                  <CardTitle className="text-base">Over 100% if the pipeline is won</CardTitle>
                  <CardDescription>
                    Counting tentative projects too. Not a problem yet — nothing
                    here has been won.
                  </CardDescription>
                </CardHeader>
                <CardContent className="divide-y p-0">
                  {extra.map((person) => (
                    <div key={person.user_id} className="p-3 text-sm">
                      <span className="font-medium">{person.display_name}</span>
                      <span className="text-muted-foreground">
                        {" "}
                        — {person.days} day{person.days === 1 ? "" : "s"} from {person.first} to{" "}
                        {person.last}, peaking at {person.peak_percent}%
                      </span>
                    </div>
                  ))}
                </CardContent>
              </Card>
            );
          })()}
        </TabsContent>

        <TabsContent value="utilisation" className="space-y-3 pt-4">
          <UtilisationTab />
        </TabsContent>

        <TabsContent value="categories" className="space-y-3 pt-4">
          <CategoriesTab financials={data.financials} />
        </TabsContent>

        {data.financials && (
          <TabsContent value="resources" className="space-y-3 pt-4">
            <ResourcesTab />
          </TabsContent>
        )}

        {data.financials && (
          <TabsContent value="bench" className="space-y-3 pt-4">
            <BenchTab />
            <HiringCard />
          </TabsContent>
        )}

        {data.financials && (
          <TabsContent value="money" className="space-y-3 pt-4">
            <MoneyTab onOpenProject={setProjectId} projects={data.projects} />
          </TabsContent>
        )}

        <TabsContent value="coverage" className="space-y-3 pt-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Who has logged what</CardTitle>
              <CardDescription>
                Working days only — weekends, holidays, full days of leave and
                approved full days on duty are not gaps. Work from home and
                client location are working days.
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y p-0">
              <div className="p-4">
                <ProgressBars
                  rows={data.coverage.people.map((p) => ({
                    name: p.display_name,
                    value: p.logged_days,
                    max: p.expected_days,
                    colour: p.logged_days >= p.expected_days ? "#10b981" : "#0ea5e9",
                  }))}
                  formatValue={(v, max) => `${v}/${max ?? "—"} days`}
                />
              </div>
              {data.coverage.people.map((person) => (
                <div key={person.user_id} className="flex items-center gap-3 p-3 text-sm">
                  <span className="flex-1 font-medium">{person.display_name}</span>
                  <span className="tabular-nums text-muted-foreground">
                    {person.logged_days}/{person.expected_days} days
                  </span>
                  {person.missing_days.length > 0 && (
                    <Badge variant="outline">{person.missing_days.length} missing</Badge>
                  )}
                </div>
              ))}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}

/**
 * FR-ANALYTICS-05, given the position it deserves.
 *
 * Everything else on this page is only as trustworthy as this number, so it
 * sits above the tabs rather than inside one.
 */
function CoverageBanner({ coverage }: { coverage: Coverage }) {
  if (coverage.coverage === null) return null;
  const ratio = Number(coverage.coverage);
  const complete = ratio >= 0.95;

  return (
    <div
      className={cn(
        "rounded-md border p-3 text-sm",
        complete
          ? "border-border bg-muted/50"
          : "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
      )}
    >
      <p className="font-medium">
        {Math.round(ratio * 100)}% of the last 30 days is logged
        <span className="font-normal">
          {" "}
          ({coverage.logged_days} of {coverage.expected_days} working days)
        </span>
      </p>
      {!complete && (
        <p className="mt-1">
          Effort totals below are computed over an incomplete timesheet, so they
          are <strong>lower than reality</strong> — not merely approximate. Chase
          the gaps before quoting any of these numbers.
        </p>
      )}
    </div>
  );
}

function ProjectDetail({
  projectId,
  financials,
  onBack,
  tasks,
  meId,
}: {
  projectId: string;
  financials: boolean;
  onBack: () => void;
  /** Spec 008 FR-TASK-VIEW-03, FR-TASK-ADD-05 — the project's task panel,
   *  with Add task pre-linked, once phase 2 of tasks is on for the reader. */
  tasks: boolean;
  meId: string;
}) {
  const { data, error } = useAsync<ProjectEffort>(() => getProjectEffort(projectId), [projectId]);

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  return (
    <div className="space-y-3">
      <button onClick={onBack} className="text-sm text-muted-foreground hover:text-foreground">
        ← All projects
      </button>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{data.project.name}</CardTitle>
          <CardDescription>
            {data.project.client ?? "Internal"} · {data.total.logged_hours}h logged
            {data.total.budget_hours && ` of ${data.total.budget_hours}h budgeted`} ·{" "}
            {data.total.hours_office}h office, {data.total.hours_home}h home
          </CardDescription>
          {financials && (
            <p className="text-xs">
              <Link
                href={`/analytics/statement?project=${projectId}&period=${isoMonth(new Date())}`}
                className="underline underline-offset-2"
              >
                Effort statement for this month →
              </Link>
            </p>
          )}
        </CardHeader>
      </Card>

      {/* Spec 003 FR-FIN-04 — money, only for the manager tier. A separate
          request behind a separate guard, so the effort view above never
          carries a figure it must not. */}
      {data.phases.length > 0 && (
        <Card>
          <CardContent className="p-4">
            <ProgressBars
              rows={data.phases.map((phase) => ({
                name: phase.label ?? phase.phase,
                value: Number(phase.logged_hours ?? 0),
                max: phase.budget_hours ? Number(phase.budget_hours) : null,
                hint: phase.budget_hours ? undefined : "no budget",
              }))}
              formatValue={(v, max) => (max === null ? `${v}h` : `${v} / ${max}h`)}
            />
          </CardContent>
        </Card>
      )}

      {financials && <HealthBlock projectId={projectId} />}
      {financials && <ProjectMoney projectId={projectId} />}

      {tasks && <ProjectTasks projectId={projectId} meId={meId} />}

      {data.phases.map((phase) => {
        const over = phase.over_by !== null && phase.over_by !== undefined;
        return (
          <Card key={phase.id} className={cn(over && "border-destructive/50")}>
            <CardContent className="space-y-2 p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-medium">{phase.label}</span>
                <span className="text-xs text-muted-foreground">
                  {phase.starts_on} → {phase.ends_on}
                </span>
                {over && <Badge variant="destructive">over by {phase.over_by}h</Badge>}
              </div>
              <p className="text-sm">
                <span className="text-2xl font-semibold tabular-nums">{phase.logged_hours}</span>
                <span className="text-muted-foreground">
                  {phase.budget_hours ? ` of ${phase.budget_hours} hours` : " hours (no budget set)"}
                </span>
              </p>
              <p className="text-xs text-muted-foreground">
                {phase.hours_office}h office · {phase.hours_home}h home
              </p>
              {/* NFR-04 — every total decomposes. Sorted by name, never by
                  hours: ordering by contribution is how a table quietly
                  becomes a leaderboard. */}
              {phase.people && phase.people.length > 0 && (
                <p className="text-xs text-muted-foreground">
                  {phase.people.map((p) => `${p.display_name} ${p.hours}h`).join(" · ")}
                </p>
              )}
            </CardContent>
          </Card>
        );
      })}

      {Number(data.outside_any_phase.logged_hours) > 0 && (
        <Card className="border-amber-300 dark:border-amber-800">
          <CardContent className="space-y-1 p-4">
            <p className="text-sm font-medium">Logged outside every phase window</p>
            <p className="text-2xl font-semibold tabular-nums">
              {data.outside_any_phase.logged_hours}
              <span className="ml-1 text-sm font-normal text-muted-foreground">hours</span>
            </p>
            <p className="text-xs text-muted-foreground">
              Work on this project on dates no phase covers — usually a phase whose
              dates need extending, and exactly the overrun that goes unnoticed
              when it is not named.
            </p>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Spec 003 — money and resourcing. Rendered only for the manager tier.
// ---------------------------------------------------------------------------

const money = (currency: string, value: string | null) =>
  value === null ? "—" : `${currency} ${formatMoney(value)}`;

/**
 * FR-FIN-06 given the same treatment as coverage: an incomplete figure is
 * flagged BEFORE the number, because a margin that quietly omits somebody's
 * cost is a better number than the truth and will be quoted as the truth.
 */
function IncompleteNotice({
  unrated,
  what,
}: {
  unrated: { user_id: string; display_name: string }[];
  what: string;
}) {
  if (unrated.length === 0) return null;
  return (
    <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
      <p className="font-medium">
        {what} {unrated.length === 1 ? "is" : "are"} incomplete
      </p>
      <p className="mt-1">
        {unrated.map((p) => p.display_name).join(", ")}{" "}
        {unrated.length === 1 ? "has" : "have"} no CTC recorded for some of these
        days, so their time costs an <strong>unknown</strong> amount — not
        nothing. An admin records CTC under Admin → People.
      </p>
    </div>
  );
}

function ProjectMoney({ projectId }: { projectId: string }) {
  const { data, error } = useAsync<ProjectFinancials>(
    () => getProjectFinancials(projectId),
    [projectId]
  );

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return null;

  const c = data.currency;
  return (
    <div className="space-y-3">
      <IncompleteNotice unrated={data.unrated} what="Cost and margin" />
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Money</CardTitle>
          <CardDescription>
            Cost is hours × each person&apos;s hourly cost from the CTC in force on
            the day the hours were logged, so a CTC change later never re-prices
            this project.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Figure label="Revenue" value={money(c, data.revenue)} />
            <Figure
              label={data.complete ? "Cost (COGS)" : "Cost so far (incomplete)"}
              value={money(c, data.complete ? data.cogs : data.cogs_partial)}
              muted={!data.complete}
            />
            <Figure label="Margin" value={money(c, data.margin)} />
            <Figure
              label="Margin %"
              value={data.margin_pct === null ? "—" : `${data.margin_pct}%`}
            />
          </div>
          {data.revenue === null && (
            <p className="text-xs text-muted-foreground">
              No revenue set for this project, so there is no margin to report.
              Set it under Projects.
            </p>
          )}
          {data.people.length > 0 && (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left text-xs text-muted-foreground">
                  <th className="py-2 font-medium">Person</th>
                  <th className="py-2 text-right font-medium">Hours</th>
                  <th className="py-2 text-right font-medium">Cost</th>
                  <th className="py-2 text-right font-medium">Attributed revenue</th>
                </tr>
              </thead>
              {/* Sorted by name, never by money — spec 003 §9. */}
              <tbody className="divide-y">
                {data.people.map((p) => (
                  <tr key={p.user_id}>
                    <td className="py-2">{p.display_name}</td>
                    <td className="py-2 text-right tabular-nums">{p.hours}</td>
                    <td className="py-2 text-right tabular-nums">
                      {p.cogs === null ? (
                        <Badge variant="outline">unrated</Badge>
                      ) : (
                        money(c, p.cogs)
                      )}
                    </td>
                    <td className="py-2 text-right tabular-nums">
                      {money(c, p.attributed_revenue)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function Figure({ label, value, muted }: { label: string; value: string; muted?: boolean }) {
  return (
    <div>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn("text-lg font-semibold tabular-nums", muted && "text-muted-foreground")}>
        {value}
      </p>
    </div>
  );
}

/**
 * FR-FIN-05 — each person across every project.
 *
 * Per project AND per person is the whole of what spec 003 asks for. There is
 * no column sort here on purpose: sorting by cost or by attributed revenue is
 * how this table becomes a leaderboard without anybody deciding it should
 * (spec 003 §9).
 */
function MoneyTab({
  projects,
  onOpenProject,
}: {
  projects: Project[];
  onOpenProject: (id: string) => void;
}) {
  const { data, error } = useAsync<PeopleFinancials>(() => getPeopleFinancials(), []);

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  const c = data.currency;
  return (
    <div className="space-y-3">
      <IncompleteNotice unrated={data.unrated} what="Some of these figures" />

      <MonthlyProfit currency={c} />

      <InvoicesCard onOpenProject={onOpenProject} />

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Per person, across projects</CardTitle>
          <CardDescription>
            Attributed revenue is each project&apos;s revenue shared out by hours.
            It says what a person&apos;s time went into, not what they are worth —
            and it is never shown to the person themselves.
          </CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto p-0">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th className="p-3 font-medium">Person</th>
                <th className="p-3 text-right font-medium">Projects</th>
                <th className="p-3 text-right font-medium">Hours</th>
                <th className="p-3 text-right font-medium">Cost</th>
                <th className="p-3 text-right font-medium">Attributed revenue</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.people.length === 0 && (
                <tr>
                  <td colSpan={5} className="p-4 text-muted-foreground">
                    No project hours logged yet.
                  </td>
                </tr>
              )}
              {data.people.map((p) => (
                <tr key={p.user_id}>
                  <td className="p-3 font-medium">{p.display_name}</td>
                  <td className="p-3 text-right tabular-nums">{p.projects}</td>
                  <td className="p-3 text-right tabular-nums">{p.hours}</td>
                  <td className="p-3 text-right tabular-nums">
                    {p.complete ? money(c, p.cogs) : <Badge variant="outline">incomplete</Badge>}
                  </td>
                  <td className="p-3 text-right tabular-nums">{money(c, p.attributed_revenue)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Per project</CardTitle>
          <CardDescription>Open a project for its revenue, cost and margin.</CardDescription>
        </CardHeader>
        <CardContent className="divide-y p-0">
          {byCategory(projects).map((group) => (
            <div key={group.category} className="divide-y">
              <p className="bg-muted/40 px-3 py-2 text-xs font-semibold text-muted-foreground">
                {group.label}
              </p>
              {group.items.map((project) => (
                <button
                  key={project.id}
                  onClick={() => onOpenProject(project.id)}
                  className="flex w-full items-center gap-3 p-3 text-left hover:bg-muted/60"
                >
                  <span className="flex-1 text-sm font-medium">{project.name}</span>
                  {project.is_archived && <Badge variant="outline">archived</Badge>}
                  <span className="tabular-nums text-sm text-muted-foreground">
                    {project.logged_hours}h
                  </span>
                </button>
              ))}
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}

const INVOICE_BADGE: Record<InvoiceStatus, string> = {
  upcoming: "border-border text-muted-foreground",
  due: "bg-amber-100 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200",
  overdue: "bg-destructive/10 text-destructive dark:bg-destructive/20",
  invoiced: "bg-secondary text-secondary-foreground",
  payment_overdue: "bg-destructive/10 text-destructive dark:bg-destructive/20",
  paid: "bg-emerald-100 text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200",
};

/**
 * Spec 006 FR-MILE-07 — every milestone on every project, where it stands and
 * what is owed. Overdue means past its due date and not invoiced; payment
 * overdue means invoiced and unpaid past the payment terms. The totals are
 * over everything, whichever status the list is filtered to.
 */
function InvoicesCard({ onOpenProject }: { onOpenProject: (id: string) => void }) {
  const { data, error } = useAsync<Invoices>(() => getInvoices(), []);
  const [status, setStatus] = useState<InvoiceStatus | "all">("all");

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  const c = data.currency;
  const count = (s: InvoiceStatus) => data.invoices.filter((i) => i.status === s).length;
  const rows = status === "all" ? data.invoices : data.invoices.filter((i) => i.status === status);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Invoices</CardTitle>
        <CardDescription>
          Every milestone across projects. An invoice is payment overdue once it is unpaid{" "}
          {data.payment_terms_days} days after its invoice date. Record invoice numbers and
          payments on the project, under Projects.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 p-0">
        <div className="grid grid-cols-2 gap-3 px-4 sm:grid-cols-4">
          <Figure label="Receivable" value={money(c, data.totals.receivable)} />
          <Figure label="Overdue receivable" value={money(c, data.totals.overdue_receivable)} />
          <Figure label="Due next 30 days" value={money(c, data.totals.due_next_30_days)} />
          <Figure label="Paid this month" value={money(c, data.totals.paid_this_month)} />
        </div>
        <div className="flex flex-wrap gap-1 px-4">
          <Button variant={status === "all" ? "secondary" : "outline"} size="sm" onClick={() => setStatus("all")}>
            All ({data.invoices.length})
          </Button>
          {INVOICE_STATUSES.map((s) => (
            <Button key={s} variant={status === s ? "secondary" : "outline"} size="sm" onClick={() => setStatus(s)}>
              {INVOICE_STATUS_LABEL[s]} ({count(s)})
            </Button>
          ))}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th className="p-3 font-medium">Project</th>
                <th className="p-3 font-medium">Milestone</th>
                <th className="p-3 text-right font-medium">Amount</th>
                <th className="p-3 font-medium">Due</th>
                <th className="p-3 font-medium">Invoice</th>
                <th className="p-3 font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.length === 0 && (
                <tr>
                  <td colSpan={6} className="p-4 text-muted-foreground">
                    {data.invoices.length === 0 ? "No milestones yet. Add them on a project, under Projects." : "None with this status."}
                  </td>
                </tr>
              )}
              {rows.map((i) => (
                <tr key={i.id}>
                  <td className="p-3">
                    <button onClick={() => onOpenProject(i.project_id)} className="text-left font-medium hover:underline">
                      {i.project_name}
                    </button>
                    {i.client && <span className="block text-xs text-muted-foreground">{i.client}</span>}
                  </td>
                  <td className="p-3">{i.name}</td>
                  <td className="p-3 text-right tabular-nums whitespace-nowrap">{money(c, i.amount)}</td>
                  <td className="p-3 tabular-nums whitespace-nowrap">{i.due_on}</td>
                  <td className="p-3 text-xs whitespace-nowrap">
                    {i.invoiced_on ? (
                      <>
                        {i.invoice_number ?? "No number"}
                        <span className="block text-muted-foreground">
                          {i.invoiced_on}
                          {i.paid_on ? ` · paid ${i.paid_on}` : i.payment_due_on ? ` · pay by ${i.payment_due_on}` : ""}
                        </span>
                      </>
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </td>
                  <td className="p-3 whitespace-nowrap">
                    <Badge variant="outline" className={INVOICE_BADGE[i.status]}>
                      {INVOICE_STATUS_LABEL[i.status]}
                    </Badge>
                    {i.days_overdue > 0 && (
                      <span className="block text-xs text-muted-foreground">
                        {i.days_overdue} day{i.days_overdue === 1 ? "" : "s"} late
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}

/**
 * Spec 005 FR-PNL — revenue, cost and profit by month.
 *
 * Past months are actual (logged hours), the current and future months are
 * planned (allocations). Incompleteness is loud per cell: a person with no
 * CTC for some of the month, or a project with revenue but no timeline, says
 * so where the number would otherwise be quietly wrong.
 */
function MonthlyProfit({ currency }: { currency: string }) {
  // Spec 006 §Y — a full calendar or financial year, remembered on this device.
  const frame = useYearFrame();
  const { data, error } = useAsync<Pnl>(() => getPnl(frame.start, frame.end), [frame.start, frame.end]);
  const [view, setView] = useState<"people" | "projects" | "categories">("people");

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  const label = (period: string) =>
    new Date(`${period}-01T00:00:00`).toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
  const pct = (v: string | null) => (v === null ? "—" : `${Number(v).toFixed(0)}%`);
  const amt = (v: string | null) => (v === null ? "?" : formatMoney(v));

  type Row = { key: string; name: string; cells: PnlCell[]; note: string | null; heading?: boolean };
  const visibleProjects = data.projects.filter(
    (p) => !p.is_archived || p.cells.some((c) => Number(c.revenue) > 0)
  );
  const rows: Row[] =
    view === "people"
      ? data.people.map((p) => ({ key: p.user_id, name: p.display_name, cells: p.cells, note: null }))
      : view === "categories"
        ? data.categories.map((c) => ({ key: c.category, name: c.label, cells: c.cells, note: null }))
        : // Spec 005 FR-PNL-04 — projects grouped under their category's total.
          byCategory(visibleProjects).flatMap((group) => [
            {
              key: `cat-${group.category}`,
              name: group.label,
              cells: data.categories.find((c) => c.category === group.category)?.cells ?? [],
              note: null,
              heading: true,
            },
            ...group.items.map((p) => ({
              key: p.project_id,
              name: p.project_name,
              cells: p.cells as PnlCell[],
              note: p.revenue !== null && !p.has_timeline ? "no phases, so no monthly revenue" : null,
            })),
          ]);

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex-1">
            <CardTitle className="text-base">By month · {frame.label}</CardTitle>
            <CardDescription>
              Revenue, cost and profit. Months that have ended use logged hours;
              the current month and the future use allocations and are marked planned.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-1">
            <Button variant={view === "people" ? "secondary" : "outline"} size="sm" onClick={() => setView("people")}>
              People
            </Button>
            <Button variant={view === "projects" ? "secondary" : "outline"} size="sm" onClick={() => setView("projects")}>
              Projects
            </Button>
            <Button
              variant={view === "categories" ? "secondary" : "outline"}
              size="sm"
              onClick={() => setView("categories")}
            >
              Categories
            </Button>
            <YearFrameControl frame={frame} />
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 p-0">
        {data.unrated.length > 0 && (
          <div className="px-4 pt-1">
            <IncompleteNotice unrated={data.unrated} what="Some months" />
          </div>
        )}
        <div className="px-2">
          <MoneyByMonth
            currency={currency}
            rows={data.months.map((m, i) => ({
              period: m.period,
              revenue: Number(data.totals[i].revenue),
              cost: data.totals[i].cost === null ? null : Number(data.totals[i].cost),
              profit_pct: data.totals[i].profit_pct === null ? null : Number(data.totals[i].profit_pct),
              planned: m.basis === "planned",
            }))}
          />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="sticky left-0 bg-card p-2 font-medium">
                  {view === "people" ? "Person" : view === "categories" ? "Category" : "Project"}
                </th>
                {data.months.map((m) => (
                  <th key={m.period} className="p-2 text-right font-medium whitespace-nowrap">
                    {label(m.period)}
                    {m.basis === "planned" && (
                      <span className="block text-[10px] font-normal">planned</span>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((row) => (
                <tr key={row.key} className={cn(row.heading && "bg-muted/40")}>
                  <td
                    className={cn(
                      "sticky left-0 p-2 font-medium whitespace-nowrap",
                      row.heading ? "bg-muted/40 font-semibold" : "bg-card"
                    )}
                  >
                    {row.name}
                    {row.note && <span className="block text-[10px] font-normal text-muted-foreground">{row.note}</span>}
                  </td>
                  {row.cells.map((cell, i) => (
                    <td
                      key={i}
                      className={cn(
                        "p-2 text-right tabular-nums align-top",
                        !cell.complete && "bg-amber-50 dark:bg-amber-950/30"
                      )}
                      title={`${currency} ${amt(cell.revenue)} revenue · ${amt(cell.cost)} cost${
                        cell.complete ? "" : " · incomplete"
                      }`}
                    >
                      <span className={cn("block font-medium", cell.profit !== null && Number(cell.profit) < 0 && "text-destructive")}>
                        {pct(cell.profit_pct)}
                      </span>
                      <span className="block text-muted-foreground">{amt(cell.revenue)}</span>
                      <span className="block text-muted-foreground">−{amt(cell.cost)}</span>
                    </td>
                  ))}
                </tr>
              ))}
              <tr className="border-t-2 font-medium">
                <td className="sticky left-0 bg-card p-2">Total</td>
                {data.totals.map((cell, i) => (
                  <td key={i} className="p-2 text-right tabular-nums align-top">
                    <span className="block">{pct(cell.profit_pct)}</span>
                    <span className="block text-muted-foreground">{amt(cell.revenue)}</span>
                    <span className="block text-muted-foreground">−{amt(cell.cost)}</span>
                    {Number(cell.unattributed) > 0 && (
                      <span className="block text-[10px] font-normal text-amber-700 dark:text-amber-300">
                        {amt(cell.unattributed)} unattributed
                      </span>
                    )}
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
        <p className="px-4 pb-3 text-[11px] text-muted-foreground">
          Each cell: profit %, then revenue, then cost. &ldquo;?&rdquo; means a
          CTC is missing for some of the month. Sorted by name.
        </p>
        {data.pipeline.projects.length > 0 && (
          <PipelineBlock data={data} currency={currency} label={label} amt={amt} />
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Spec 005 FR-PNL-05 — tentative projects, kept apart from every figure above.
 * Weighted is revenue × the chance of winning. The cost is the planned cost of
 * the people pencilled in; they are paid anyway, so it is already inside the
 * people's cost above and must never be added to it.
 */
function PipelineBlock({
  data,
  currency,
  label,
  amt,
}: {
  data: Pnl;
  currency: string;
  label: (period: string) => string;
  amt: (v: string | null) => string;
}) {
  return (
    <div className="space-y-2 border-t border-dashed pt-3">
      <div className="px-4">
        <p className="text-sm font-medium">{data.pipeline.label}</p>
        <p className="text-xs text-muted-foreground">
          Planned work not yet won. Each cell: revenue, then weighted by the
          chance of winning, then the planned cost of the people pencilled in
          (already inside their cost above). None of it is in the totals.
        </p>
      </div>
      {data.pipeline.unrated.length > 0 && (
        <div className="px-4">
          <IncompleteNotice unrated={data.pipeline.unrated} what="Some pipeline months" />
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="sticky left-0 bg-card p-2 font-medium">Tentative project</th>
              {data.months.map((m) => (
                <th key={m.period} className="p-2 text-right font-medium whitespace-nowrap">
                  {label(m.period)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {data.pipeline.projects.map((p) => (
              <tr key={p.project_id} className="text-muted-foreground">
                <td className="sticky left-0 bg-card p-2 font-medium whitespace-nowrap text-foreground">
                  {p.project_name}
                  <span className="block text-[10px] font-normal text-muted-foreground">
                    {p.probability === null ? "no chance of winning set" : `${p.probability}% chance`}
                  </span>
                </td>
                {p.cells.map((cell, i) => (
                  <td
                    key={i}
                    className="p-2 text-right tabular-nums align-top"
                    title={`${currency} ${amt(cell.revenue)} revenue · ${amt(cell.cost)} cost`}
                  >
                    <span className="block">{amt(cell.revenue)}</span>
                    <span className="block">−{amt(cell.cost)}</span>
                  </td>
                ))}
              </tr>
            ))}
            <tr className="border-t-2 font-medium">
              <td className="sticky left-0 bg-card p-2">Pipeline</td>
              {data.pipeline.totals.map((cell, i) => (
                <td key={i} className="p-2 text-right tabular-nums align-top">
                  <span className="block">{amt(cell.revenue)}</span>
                  <span className="block text-muted-foreground">
                    {cell.weighted_revenue === null ? "? weighted" : `${amt(cell.weighted_revenue)} weighted`}
                  </span>
                  <span className="block text-muted-foreground">−{amt(cell.cost)}</span>
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** One colour per project, stable within a response. */
const PALETTE = [
  "bg-sky-500/80 text-white",
  "bg-emerald-500/80 text-white",
  "bg-violet-500/80 text-white",
  "bg-amber-500/85 text-black",
  "bg-rose-500/80 text-white",
  "bg-teal-500/80 text-white",
  "bg-indigo-500/80 text-white",
  "bg-orange-500/85 text-black",
  "bg-fuchsia-500/80 text-white",
  "bg-lime-500/85 text-black",
];

/** Spec 002 FR-PROJ-08 — a tentative allocation: pencilled in, not promised. */
const TENTATIVE_BAR = "opacity-50 border border-dashed border-foreground/70";

/**
 * Spec 005 FR-TL — the timeline matrix.
 *
 * People as rows, months (or weeks) as columns, each allocation a bar from
 * its start to its end. Height is the percent: 100% fills the row, two 50%
 * bars stack. Bars are positioned by date arithmetic against the visible
 * range, so a bar that begins before the range is clipped at the left edge
 * rather than lost.
 */
function ResourcesTab() {
  const [unit, setUnit] = useState<"month" | "week">("month");
  const [offset, setOffset] = useState(0);
  // Spec 006 §Y — the months view is a whole calendar or financial year.
  const frame = useYearFrame();

  const range = (() => {
    const now = new Date();
    if (unit === "month") {
      const [sy, sm] = frame.start.split("-").map(Number);
      const [ey, em] = frame.end.split("-").map(Number);
      return { start: new Date(sy, sm - 1, 1), end: new Date(ey, em, 0) };
    }
    const monday = new Date(now);
    monday.setDate(now.getDate() - ((now.getDay() + 6) % 7) + offset * 8 * 7);
    const e = new Date(monday);
    e.setDate(monday.getDate() + 8 * 7 - 1);
    return { start: monday, end: e };
  })();
  const iso = isoDate;

  const { data, error } = useAsync<Timeline>(
    () => getTimeline(iso(range.start), iso(range.end)),
    [unit, offset, frame.start, frame.end]
  );

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  const dayMs = 86400000;
  const rangeStart = new Date(`${data.start}T00:00:00`).getTime();
  const rangeEnd = new Date(`${data.end}T00:00:00`).getTime() + dayMs;
  const span = rangeEnd - rangeStart;

  // Column boundaries.
  const columns: { label: string; left: number; width: number }[] = [];
  if (unit === "month") {
    let cursor = new Date(range.start);
    while (cursor <= range.end) {
      const next = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1);
      const left = (cursor.getTime() - rangeStart) / span;
      const right = Math.min(next.getTime(), rangeEnd) - rangeStart;
      columns.push({
        label: cursor.toLocaleDateString("en-GB", { month: "short", year: "2-digit" }),
        left: left * 100,
        width: (right / span - left) * 100,
      });
      cursor = next;
    }
  } else {
    let cursor = new Date(range.start);
    while (cursor <= range.end) {
      const next = new Date(cursor);
      next.setDate(cursor.getDate() + 7);
      columns.push({
        label: cursor.toLocaleDateString("en-GB", { day: "numeric", month: "short" }),
        left: ((cursor.getTime() - rangeStart) / span) * 100,
        width: (7 * dayMs / span) * 100,
      });
      cursor = next;
    }
  }

  const ROW = 44; // px for 100%

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex-1">
            <CardTitle className="text-base">Who is on what</CardTitle>
            <CardDescription>
              One bar per allocation, coloured by project. A full-height bar is
              100% of the person; half-height is 50%. Over 100% overflows and is flagged.
              Faded, dashed bars are tentative projects — pipeline, not yet won,
              and not counted in the flag.
            </CardDescription>
          </div>
          <div className="flex gap-1">
            <Button variant={unit === "month" ? "secondary" : "outline"} size="sm" onClick={() => { setUnit("month"); setOffset(0); }}>
              Months
            </Button>
            <Button variant={unit === "week" ? "secondary" : "outline"} size="sm" onClick={() => { setUnit("week"); setOffset(0); }}>
              Weeks
            </Button>
            {unit === "month" ? (
              <YearFrameControl frame={frame} />
            ) : (
              <>
                <Button variant="outline" size="icon" onClick={() => setOffset(offset - 1)} aria-label="Earlier">
                  <ChevronLeft className="size-4" />
                </Button>
                <Button variant="outline" size="icon" onClick={() => setOffset(offset + 1)} aria-label="Later">
                  <ChevronRight className="size-4" />
                </Button>
              </>
            )}
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 p-0">
        {data.projects.length > 0 && (
          <div className="flex flex-wrap gap-2 px-4 text-xs">
            {data.projects.map((p) => (
              <span
                key={p.project_id}
                className={cn(
                  "rounded px-2 py-0.5",
                  PALETTE[p.colour % PALETTE.length],
                  p.tentative && TENTATIVE_BAR
                )}
              >
                {p.name}
                {p.tentative && " (tentative)"}
              </span>
            ))}
          </div>
        )}
        <div className="overflow-x-auto">
          <div className="min-w-[720px]">
            {/* Header */}
            <div className="flex border-b text-xs text-muted-foreground">
              <div className="w-36 shrink-0 p-2 font-medium">Person</div>
              <div className="relative h-8 flex-1">
                {columns.map((c, i) => (
                  <div
                    key={i}
                    className="absolute top-0 h-full border-l px-1 py-2 whitespace-nowrap overflow-hidden"
                    style={{ left: `${c.left}%`, width: `${c.width}%` }}
                  >
                    {c.label}
                  </div>
                ))}
              </div>
            </div>
            {/* Rows */}
            {data.people.map((person) => {
              // Stack bars: each bar occupies a vertical slice proportional
              // to its percent, in order; the row grows past 100% when over.
              let top = 0;
              const bars = person.allocations.map((bar) => {
                const s = Math.max(new Date(`${bar.starts_on}T00:00:00`).getTime(), rangeStart);
                const e = Math.min(new Date(`${bar.ends_on}T00:00:00`).getTime() + dayMs, rangeEnd);
                const height = (Number(bar.percent) / 100) * ROW;
                const placed = { ...bar, left: ((s - rangeStart) / span) * 100, width: ((e - s) / span) * 100, top, height };
                top += height;
                return placed;
              });
              const rowHeight = Math.max(ROW, top);
              return (
                <div key={person.user_id} className={cn("flex border-b", person.over && "bg-destructive/5")}>
                  <div className="w-36 shrink-0 p-2 text-sm font-medium whitespace-nowrap">
                    {person.display_name}
                    {person.over && (
                      <span className="block text-[10px] font-normal text-destructive">
                        peaks at {person.peak_percent}%
                      </span>
                    )}
                    {!person.over && person.over_with_tentative && (
                      <span className="block text-[10px] font-normal text-muted-foreground">
                        {person.peak_with_tentative}% with pipeline
                      </span>
                    )}
                  </div>
                  <div className="relative flex-1" style={{ height: rowHeight + 8 }}>
                    {columns.map((c, i) => (
                      <div key={i} className="absolute top-0 h-full border-l border-border/60" style={{ left: `${c.left}%` }} />
                    ))}
                    {bars.map((bar) => (
                      <div
                        key={bar.id}
                        title={`${bar.project_name}${bar.tentative ? " (tentative)" : ""} · ${bar.percent}% · ${bar.starts_on} → ${bar.ends_on}`}
                        className={cn(
                          "absolute overflow-hidden rounded px-1.5 text-[11px] leading-tight whitespace-nowrap",
                          PALETTE[bar.colour % PALETTE.length],
                          bar.tentative && TENTATIVE_BAR
                        )}
                        style={{
                          left: `${bar.left}%`,
                          width: `calc(${bar.width}% - 2px)`,
                          top: bar.top + 4,
                          height: Math.max(bar.height - 2, 12),
                          lineHeight: `${Math.max(bar.height - 2, 12)}px`,
                        }}
                      >
                        {bar.project_name} {bar.percent}%
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}
            {data.people.every((p) => p.allocations.length === 0) && (
              <p className="p-4 text-sm text-muted-foreground">Nobody is allocated in this range.</p>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Spec 006 — health, utilisation, bench, hiring
// ---------------------------------------------------------------------------

const RAG: Record<"green" | "amber" | "red", string> = {
  green: "bg-emerald-500",
  amber: "bg-amber-500",
  red: "bg-red-500",
};

function RagDot({ colour }: { colour: "green" | "amber" | "red" }) {
  return <span className={cn("inline-block size-2.5 rounded-full", RAG[colour])} title={colour} aria-label={colour} />;
}

/** FR-HEALTH-03 — every input beside its colour, so a red can be argued with. */
function HealthBlock({ projectId }: { projectId: string }) {
  const { data, error } = useAsync<ProjectHealth>(() => getProjectHealth(projectId), [projectId]);
  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <RagDot colour={data.overall} /> Health: {data.overall}
        </CardTitle>
        <CardDescription>
          Burn against the timeline, margin to date against plan, and schedule. The inputs are shown
          so the colour can be checked.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {(() => {
          const burn = data.dimensions.find((d) => d.key === "burn");
          const burnPct = burn?.inputs.burn_pct != null ? Number(burn.inputs.burn_pct) : null;
          const elapsed = burn?.inputs.elapsed_pct != null ? Number(burn.inputs.elapsed_pct) : null;
          if (burnPct === null && elapsed === null) return null;
          return (
            <ProgressBars
              rows={[
                { name: "Budget used", value: burnPct ?? 0, max: 100, colour: "#f59e0b" },
                { name: "Timeline elapsed", value: elapsed ?? 0, max: 100, colour: "#0ea5e9" },
              ]}
              formatValue={(v) => `${v}%`}
            />
          );
        })()}
        <div className="grid gap-3 sm:grid-cols-3">
        {data.dimensions.map((d) => (
          <div key={d.key} className="rounded-md border p-3 text-sm">
            <p className="flex items-center gap-2 font-medium capitalize">
              <RagDot colour={d.colour} /> {d.key}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">{d.detail}</p>
            <dl className="mt-2 space-y-0.5 text-xs">
              {Object.entries(d.inputs).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-2">
                  <dt className="text-muted-foreground">{k.replaceAll("_", " ")}</dt>
                  <dd className="tabular-nums">{v === null ? "—" : String(v)}</dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
        </div>
      </CardContent>
    </Card>
  );
}

/** FR-UTIL — billable against capacity, per person per month. Sorted by name. */
function UtilisationTab() {
  const frame = useYearFrame();
  const { data, error } = useAsync<Utilisation>(() => getUtilisation(frame.start, frame.end), [frame.start, frame.end]);
  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;
  const months = data.people[0]?.months.map((m) => m.period) ?? [];
  const label = (p: string) => new Date(`${p}-01T00:00:00`).toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex-1">
            <CardTitle className="text-base">Utilisation · {frame.label}</CardTitle>
            <CardDescription>
              Billable hours (projects with a client) as a share of capacity, which is working days less
              approved leave. Target {data.target_pct}%. Internal projects and activities such as learning
              are shown but not billable.
            </CardDescription>
          </div>
          <YearFrameControl frame={frame} />
        </div>
      </CardHeader>
      <CardContent className="overflow-x-auto p-0">
        <div className="px-2 pt-2">
          <LinesByPerson
            months={months}
            target={Number(data.target_pct)}
            series={data.people.map((p) => ({
              name: p.display_name,
              values: p.months.map((m) => (m.utilisation_pct === null ? null : Number(m.utilisation_pct))),
            }))}
          />
        </div>
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="sticky left-0 bg-card p-2 font-medium">Person</th>
              {months.map((m) => (
                <th key={m} className="p-2 text-right font-medium whitespace-nowrap">{label(m)}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {data.people.map((p) => (
              <tr key={p.user_id}>
                <td className="sticky left-0 bg-card p-2 font-medium whitespace-nowrap">{p.display_name}</td>
                {p.months.map((m) => (
                  <td
                    key={m.period}
                    className={cn("p-2 text-right tabular-nums align-top", m.below_target && m.utilisation_pct !== null && "text-amber-700 dark:text-amber-300")}
                    title={`billable ${m.billable}h · internal ${m.internal}h · activities ${m.activity}h · capacity ${m.capacity}h`}
                  >
                    <span className="block font-medium">{m.utilisation_pct === null ? "—" : `${m.utilisation_pct}%`}</span>
                    <span className="block text-muted-foreground">{m.billable}/{m.capacity}h</span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

/**
 * Spec 002 FR-ANALYTICS-09 — hours by project category, month by month.
 *
 * Hours for everyone who sees this page; the money by category (005
 * FR-PNL-04) only on the capability, and fetched only then — the route is
 * ManagerDep regardless. One year frame drives both cards so they always
 * show the same months.
 */
function CategoriesTab({ financials }: { financials: boolean }) {
  const frame = useYearFrame();
  return (
    <>
      <CategoryHours frame={frame} />
      {financials && <CategoryMoney frame={frame} />}
    </>
  );
}

const monthHeading = (period: string) =>
  new Date(`${period}-01T00:00:00`).toLocaleDateString("en-GB", { month: "short", year: "2-digit" });

function CategoryHours({ frame }: { frame: YearFrame }) {
  const { data, error } = useAsync<CategoryEffort>(
    () => getCategoryEffort(frame.start, frame.end),
    [frame.start, frame.end]
  );
  const [series, setSeries] = useState<"logged" | "planned">("logged");

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  const hours = (v: string | null) => (v === null ? "—" : `${Number(v)}h`);
  // The activities row has no plan, so it drops out of the planned chart
  // rather than drawing as zero.
  const charted = data.categories.filter((c) => series === "logged" || c.category !== "activity");

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex-1">
            <CardTitle className="text-base">Hours by category · {frame.label}</CardTitle>
            <CardDescription>
              Hours logged against each kind of project, and hours planned by allocations (net of
              holidays and leave). Tentative projects are not planned until they are won. Time on no
              project — learning, admin and the like — is its own row. Logged totals are only as
              complete as the timesheet.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-1">
            <Button variant={series === "logged" ? "secondary" : "outline"} size="sm" onClick={() => setSeries("logged")}>
              Logged
            </Button>
            <Button variant={series === "planned" ? "secondary" : "outline"} size="sm" onClick={() => setSeries("planned")}>
              Planned
            </Button>
            <YearFrameControl frame={frame} />
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 p-0">
        <div className="px-2">
          <StackedByMonth
            unit="h"
            months={data.months.map((m) => m.period)}
            series={charted.map((c) => ({
              name: c.label,
              values: c.cells.map((cell) => Number(series === "logged" ? cell.logged_hours : (cell.planned_hours ?? 0))),
            }))}
          />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="sticky left-0 bg-card p-2 font-medium">Category</th>
                {data.months.map((m) => (
                  <th key={m.period} className="p-2 text-right font-medium whitespace-nowrap">
                    {monthHeading(m.period)}
                    {m.basis === "planned" && <span className="block text-[10px] font-normal">planned</span>}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.categories.map((c) => (
                <tr key={c.category}>
                  <td className="sticky left-0 bg-card p-2 font-medium whitespace-nowrap">{c.label}</td>
                  {c.cells.map((cell, i) => (
                    <td key={i} className="p-2 text-right tabular-nums align-top">
                      <span className="block font-medium">{hours(cell.logged_hours)}</span>
                      <span className="block text-muted-foreground">{hours(cell.planned_hours)}</span>
                    </td>
                  ))}
                </tr>
              ))}
              <tr className="border-t-2 font-medium">
                <td className="sticky left-0 bg-card p-2">Total</td>
                {data.totals.map((cell, i) => (
                  <td key={i} className="p-2 text-right tabular-nums align-top">
                    <span className="block">{hours(cell.logged_hours)}</span>
                    <span className="block text-muted-foreground">{hours(cell.planned_hours)}</span>
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
        <p className="px-4 pb-3 text-[11px] text-muted-foreground">
          Each cell: hours logged, then hours planned. Categories in fixed order, never by hours.
        </p>
      </CardContent>
    </Card>
  );
}

/** Spec 005 FR-PNL-04 — the profit table's category rows, for the manager tier. */
function CategoryMoney({ frame }: { frame: YearFrame }) {
  const { data, error } = useAsync<Pnl>(() => getPnl(frame.start, frame.end), [frame.start, frame.end]);

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  const pct = (v: string | null) => (v === null ? "—" : `${Number(v).toFixed(0)}%`);
  const amt = (v: string | null) => (v === null ? "?" : formatMoney(v));

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Money by category · {frame.label}</CardTitle>
        <CardDescription>
          Revenue, cost and profit per category, from the same figures as Money → By month. Months
          that have ended use logged hours; the current month and the future use allocations.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 p-0">
        {data.unrated.length > 0 && (
          <div className="px-4 pt-1">
            <IncompleteNotice unrated={data.unrated} what="Some months" />
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="sticky left-0 bg-card p-2 font-medium">Category</th>
                {data.months.map((m) => (
                  <th key={m.period} className="p-2 text-right font-medium whitespace-nowrap">
                    {monthHeading(m.period)}
                    {m.basis === "planned" && <span className="block text-[10px] font-normal">planned</span>}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.categories.map((c) => (
                <tr key={c.category}>
                  <td className="sticky left-0 bg-card p-2 font-medium whitespace-nowrap">{c.label}</td>
                  {c.cells.map((cell, i) => (
                    <td
                      key={i}
                      className={cn(
                        "p-2 text-right tabular-nums align-top",
                        !cell.complete && "bg-amber-50 dark:bg-amber-950/30"
                      )}
                      title={`${data.currency} ${amt(cell.revenue)} revenue · ${amt(cell.cost)} cost · ${amt(cell.profit)} profit${
                        cell.complete ? "" : " · incomplete"
                      }`}
                    >
                      <span className={cn("block font-medium", cell.profit !== null && Number(cell.profit) < 0 && "text-destructive")}>
                        {pct(cell.profit_pct)}
                      </span>
                      <span className="block text-muted-foreground">{amt(cell.revenue)}</span>
                      <span className="block text-muted-foreground">−{amt(cell.cost)}</span>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="px-4 pb-3 text-[11px] text-muted-foreground">
          Each cell: profit %, then revenue, then cost ({data.currency}). &ldquo;?&rdquo; means a CTC is
          missing for some of the month.
        </p>
      </CardContent>
    </Card>
  );
}

/** FR-UTIL-03 — who is under-allocated in the coming weeks. */
function BenchTab() {
  const { data, error } = useAsync<Bench>(() => getBench(8), []);
  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;
  const week = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Bench</CardTitle>
        <CardDescription>
          Allocated percent per week for the next eight weeks. Under {data.threshold_pct}% is bench —
          capacity that could take new work. Tentative projects do not count
          towards it; where they would change the week, the figure with them is shown below.
        </CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto p-0">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="sticky left-0 bg-card p-2 font-medium">Person</th>
              {data.weeks.map((w) => (
                <th key={w} className="p-2 text-center font-medium whitespace-nowrap">{week(w)}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {data.people.map((p) => (
              <tr key={p.user_id}>
                <td className="sticky left-0 bg-card p-2 font-medium whitespace-nowrap">
                  {p.display_name}
                  {p.bench_weeks > 0 && <span className="block text-[10px] font-normal text-muted-foreground">{p.bench_weeks} bench week{p.bench_weeks === 1 ? "" : "s"}</span>}
                </td>
                {p.weeks.map((w) => (
                  <td key={w.week_start} className="p-1">
                    <div className={cn("rounded px-1.5 py-1 text-center tabular-nums", w.bench ? "bg-amber-100 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200" : "bg-muted")}>
                      {w.allocated_pct}%
                      {/* FR-PROJ-08 — with tentative work pencilled in. */}
                      {Number(w.with_tentative_pct) !== Number(w.allocated_pct) && (
                        <span className="block text-[10px] opacity-70">{w.with_tentative_pct}% w/ pipeline</span>
                      )}
                    </div>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

/** FR-HIRE — demand against supply, and what the gap would cost to hire. */
function HiringCard() {
  const [ctc, setCtc] = useState("1200000");
  const frame = useYearFrame();
  const { data, error } = useAsync<Hiring>(() => getHiring(12, ctc || "0", frame.start), [ctc, frame.start]);
  if (error) return <p className="text-sm text-destructive">{error}</p>;
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex-1">
            <CardTitle className="text-base">Hiring signal · {frame.label}</CardTitle>
            <CardDescription>
              Hours the confirmed allocations demand against hours the team can supply at target utilisation.
              The shortfall in people, priced at an annual CTC you choose — an input, not anybody&apos;s figure.
              Tentative work is shown beside it and hires nobody until it is won.
            </CardDescription>
          </div>
          <YearFrameControl frame={frame} />
          <div className="space-y-1">
            <label className="text-xs text-muted-foreground" htmlFor="hire-ctc">Annual CTC to price with</label>
            <input id="hire-ctc" type="number" min="0" step="100000" className="block h-8 w-36 rounded-md border border-input bg-transparent px-2 text-sm" value={ctc} onChange={(e) => setCtc(e.target.value)} />
          </div>
        </div>
      </CardHeader>
      <CardContent className="overflow-x-auto p-0">
        {!data ? (
          <p className="p-4 text-sm text-muted-foreground">Loading…</p>
        ) : (
          <>
          <div className="px-2 pt-2">
            <BarsByMonth
              months={data.months.map((m) => m.period)}
              series={[
                { name: "Demand", values: data.months.map((m) => Number(m.demand_hours)) },
                { name: "Supply at target", values: data.months.map((m) => Number(m.supply_hours)) },
              ]}
            />
          </div>
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="p-2 font-medium">Month</th>
                <th className="p-2 text-right font-medium">Demand h</th>
                <th className="p-2 text-right font-medium">Tentative h</th>
                <th className="p-2 text-right font-medium">Supply h</th>
                <th className="p-2 text-right font-medium">Shortfall h</th>
                <th className="p-2 text-right font-medium">FTE needed</th>
                <th className="p-2 text-right font-medium">Monthly cost</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.months.map((m) => (
                <tr key={m.period} className={Number(m.fte_needed) > 0 ? "font-medium" : ""}>
                  <td className="p-2">{m.period}</td>
                  <td className="p-2 text-right tabular-nums">{m.demand_hours}</td>
                  <td className="p-2 text-right tabular-nums text-muted-foreground">{m.tentative_demand_hours}</td>
                  <td className="p-2 text-right tabular-nums">{m.supply_hours}</td>
                  <td className="p-2 text-right tabular-nums">{m.shortfall_hours}</td>
                  <td className="p-2 text-right tabular-nums">{m.fte_needed}</td>
                  <td className="p-2 text-right tabular-nums">{formatMoney(m.monthly_cost_at_ctc)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </>
        )}
      </CardContent>
    </Card>
  );
}
