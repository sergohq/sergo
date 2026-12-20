import { useEffect, useState } from "react";
import { Anchor, Badge, Loader, Popover, Stack, Text, UnstyledButton } from "@mantine/core";
import { IconAlertTriangle, IconInfoCircle } from "@tabler/icons-react";
import { api } from "../api/client";
import { dateTime as formatWhen, money, ranWith, refName } from "../lib/format";
import type { Doc, List, ProcessingJob } from "../api/types";
import { optionLabel } from "./OptionFields";

/**
 * The error to show under a row. On a finished job, the reason left by an earlier attempt ("lease
 * expired" and the like) is not an error: it reads as "stopped once and ran again".
 */
function shownError(j: ProcessingJob): string | null {
  if (!j.error) return null;
  if (j.status === "failed" || j.status === "queued" || j.status === "waiting") return j.error;
  return j.attempts > 1 ? `Stopped once (${j.error}) and ran again.` : null;
}

export function JobList({ docId, unit = "$" }: { docId: string; unit?: string }) {
  const [jobs, setJobs] = useState<ProcessingJob[] | null>(null);
  useEffect(() => {
    api<List<ProcessingJob>>(`/documents/${docId}/jobs`).then((r) => setJobs(r.items)).catch(() => setJobs([]));
  }, [docId]);
  if (jobs === null) return <Text size="xs" c="dimmed">Loading…</Text>;
  if (!jobs.length) return <Text size="sm" c="dimmed">Never processed.</Text>;
  const exact = (v: number) => money(v, unit, { precise: true });
  return (
    <div className="wb-work">
      {jobs.map((j) => (
        <div key={j.id} className="wb-work-row" data-failed={j.status === "failed" || undefined}>
          <div className="wb-work-head">
            {j.status === "waiting" || j.status === "queued" || j.status === "running"
              ? <Loader size={14} />
              : j.status === "failed"
                ? <IconAlertTriangle size={15} stroke={1.8} style={{ color: "var(--mantine-color-red-6)" }} />
                : j.status === "cancelled"
                  ? <Badge size="xs" variant="light" color="gray">Cancelled</Badge>
                  : j.status === "removed"
                  ? <Badge size="xs" variant="light" color="gray">Removed from search</Badge>
                  : <Badge size="xs" variant="light" color="green">Done</Badge>}
            <Text size="xs" fw={600}>
              {j.kind === "render" ? refName(j.processor) : ranWith(j) || "No preset"}
            </Text>
            <Text size="xs" c="dimmed" style={{ flex: 1, minWidth: 0 }} truncate>
              {j.kind === "render"
                ? `to .${j.rendition_format}`
                : j.rendition_format ? `on the ${j.rendition_format.toUpperCase()} copy` : "on the original"}
              {j.status === "waiting" && " · waiting for the PDF copy"}
              {j.attempts > 1 && ` · attempt ${j.attempts}`}
              {j.cost != null && (j.settled
                ? ` · charged ${exact(j.cost)} of ≈ ${money(j.estimate ?? 0, unit)} held`
                : ` · ${exact(j.cost)} so far of ≈ ${money(j.estimate ?? 0, unit)}`)}
              {" · "}{formatWhen(j.finished_at ?? j.started_at ?? j.created_at)}
            </Text>
          </div>
          {(shownError(j) || j.warnings.length > 0) && (
            <div className="wb-work-detail">
              {shownError(j) && (j.status === "done"
                ? <Text size="xs" c="dimmed">{shownError(j)}</Text>
                : <pre className="wb-activity-error">{shownError(j)}</pre>)}
              {j.warnings.map((w, i) => <Text key={i} size="xs" c="dimmed">{w}</Text>)}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/* ── What made these chunks ─────────────────────────────────────────────── */

/** One option value. Long text (a prompt) goes in a scrolling box. */
function OptionValue({ value }: { value: unknown }) {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return text.length > 60 || text.includes("\n")
    ? <pre className="how-made-long">{text}</pre>
    : <Text size="xs" ff="monospace">{text}</Text>;
}

/**
  * The preset name in the head of the chunks pane. A click shows the processor, version, model
  * and the options actually used. The first finished process job in the history is the one that
  * made the current chunks (reprocessing overwrites them). The history loads on click.
 */
export function HowMade({ doc, onHistory }: { doc: Doc; onHistory?: () => void }) {
  const p = doc.processing;
  const [job, setJob] = useState<ProcessingJob | null | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const load = () => {
    if (job !== undefined) return;
    api<List<ProcessingJob>>(`/documents/${doc.id}/jobs`)
      .then((js) => setJob(js.items.find((j) => j.kind === "process" && j.status === "done") ?? null))
      .catch(() => setJob(null));
  };
  useEffect(() => setJob(undefined), [doc.id, p.changed_at]);
  const rows: [string, React.ReactNode][] = job ? [
    ["Preset", refName(job.preset) ?? "—"],
    ["Processor", <>{refName(job.processor)}
      <Text size="xs" c="dimmed" ff="monospace">{[job.processor?.id, job.processor_version].filter(Boolean).join(" · ")}</Text></>],
    ...(job.model ? [["Model", refName(job.model)] as [string, React.ReactNode]] : []),
    ["Read", job.rendition_format ? `The ${job.rendition_format.toUpperCase()} copy` : "The original"],
    ["Finished", job.finished_at ? formatWhen(job.finished_at) : "—"],
  ] : [];
  return (
    <Popover position="bottom-start" withArrow shadow="md" width={380} opened={open} onChange={setOpen}>
      <Popover.Target>
        <UnstyledButton aria-label="How these chunks were made"
          onClick={() => { if (!open) load(); setOpen(!open); }}>
          <Badge size="sm" variant="light" color="gray" style={{ cursor: "pointer", textTransform: "none" }}
            rightSection={<IconInfoCircle size={12} stroke={2} />}>
            {refName(p.preset) ?? refName(p.processor) ?? "Processed"}
          </Badge>
        </UnstyledButton>
      </Popover.Target>
      <Popover.Dropdown>
        <Text size="sm" fw={600} mb={6}>How these chunks were made</Text>
        {job === undefined ? <Loader size="xs" />
          : job === null ? <Text size="xs" c="dimmed">Couldn't read the processing history.</Text>
          : (
            <Stack gap={8}>
              <div className="how-made">
                {rows.map(([k, v]) => (
                  <div key={k} className="how-made-row">
                    <Text size="xs" c="dimmed">{k}</Text><div><Text size="xs" component="div">{v}</Text></div>
                  </div>
                ))}
              </div>
              {onHistory && (
                <Anchor component="button" size="xs" ta="left" onClick={() => { setOpen(false); onHistory(); }}>
                  Processing history
                </Anchor>
              )}
              {job.options && Object.keys(job.options).length > 0 && (
                <div>
                  <Text size="xs" fw={600} mb={4}>Options</Text>
                  {job.changed_options == null && (
                    <Text size="xs" c="dimmed" mb={4}>
                      The processor has been updated since — can't tell which options were its defaults.
                    </Text>
                  )}
                  <div className="how-made">
                    {Object.entries(job.options).map(([k, v]) => {
                      // Mark options that differ from the default (set by a preset rule or
                      // by an admin for this file). The prompt is labeled even when it is
                      // the default.
                      const changed = job.changed_options?.includes(k);
                      return (
                        <div key={k} className="how-made-row">
                          <div>
                            <Text size="xs" c="dimmed">{optionLabel(k)}</Text>
                            {/* The same color as "Changed" on the presets screen. */}
                            {changed ? <Text size="xs" c="grape">Changed</Text>
                              : k === "prompt" && job.changed_options ? <Text size="xs" c="dimmed">Default</Text>
                              : null}
                          </div>
                          <OptionValue value={v} />
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </Stack>
          )}
      </Popover.Dropdown>
    </Popover>
  );
}

/* ── One pane ───────────────────────────────────────────────────────────── */
