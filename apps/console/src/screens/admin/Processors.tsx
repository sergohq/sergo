import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Button, Group, SegmentedControl, Stack, Table, Text } from "@mantine/core";
import { IconAlertTriangle, IconCpu, IconLoader2, IconServer } from "@tabler/icons-react";
import { api } from "../../api/client";
import { elapsed, extList } from "../../lib/format";
import { messageFor } from "../../lib/messages";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import { TimeAgo } from "../../components/TimeAgo";
import { toast } from "../../lib/toast";
import type { JobQueue, Processor, ProcessorInstance, ProcessorList, Ref } from "../../api/types";
import { Head, InfoRow, Section } from "../../components/Details";
import { ListFoot } from "../../components/ListFoot";
import { ConfirmModal, DetailsToggle, PlainTh, StateRow, useDetailsPane, type Confirm } from "./parts";
import { useListSelection } from "./useListSelection";
import "../../components/list.css";

/** A deleted document has no name left: show its id. */
const docName = (d: Ref) => d.name ?? d.id;

type View = "processors" | "instances" | "jobs";
type Running = JobQueue["running"][number];
type Failure = JobQueue["failures"][number];

const readsOf = (p: Processor) => (p.kind === "read" ? extList(p.input_formats) : "");
const convertsOf = (p: Processor) => (p.kind === "convert" ? `${extList(p.input_formats)} → .${p.output_format}` : "");

/**
 * Admin › Processors: the processors that containers reported, the instances running them, and
 * the queue. What processes what is set in Processing presets. The queue moves, so the screen
 * polls every 5 seconds while open.
 */
export default function AdminProcessors() {
  const { view: v, selected, nav, pick, clearOnEmpty } = useListSelection<View>("view", "processors");
  const [list, setList] = useState<ProcessorList | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();
  const [confirming, setConfirming] = useState<Confirm | null>(null);

  const view: View = v === "instances" || v === "jobs" ? v : "processors";

  const load = () =>
    api<ProcessorList>("/admin/processors")
      .then((l) => { setList(l); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  useEffect(() => { load(); }, []);
  useEffect(() => {
    const t = setInterval(() => { api<ProcessorList>("/admin/processors").then(setList).catch(() => {}); }, 5000);
    return () => clearInterval(t);
  }, []);

  async function remove(id: string) {
    try {
      await api(`/admin/processors/${id}`, { method: "DELETE" });
      toast("Processor removed — jobs waiting for it are now failed.", "ok");
      pick(null);
      await load();
    } catch (e) { toast(messageFor(e)); }
  }

  const processors = list?.processors ?? [];
  const instances = list?.instances ?? [];
  const jobs = list?.queue;
  // The queue view: running jobs first, then recent failures. Row ids get a kind prefix so
  // they do not collide.
  const jobRows: ({ key: string; run: Running } | { key: string; fail: Failure })[] = [
    ...(jobs?.running ?? []).map((r) => ({ key: `r${r.id}`, run: r })),
    ...(jobs?.failures ?? []).map((f) => ({ key: `f${f.id}`, fail: f })),
  ];
  const rows = view === "processors" ? processors.length : view === "instances" ? instances.length : jobRows.length;
  const proc = view === "processors" ? processors.find((p) => p.id === selected) : undefined;
  const inst = view === "instances" ? instances.find((i) => i.id === selected) : undefined;
  const job = view === "jobs" ? jobRows.find((r) => r.key === selected) : undefined;
  const footText = state !== "ready" ? "" : rows === 0 ? "Nothing here"
    : view === "processors" ? `${rows} ${rows === 1 ? "processor" : "processors"} · ${processors.filter((p) => p.alive).length} running`
    : view === "instances" ? `${rows} ${rows === 1 ? "instance" : "instances"} · ${instances.filter((i) => i.alive).length} up`
    : `${jobs?.running.length ?? 0} running · ${jobs?.failures.length ?? 0} recent failures`;
  const cols = 4;

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Processors</h1>
            <div style={{ flex: 1 }} />
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>
          <div className="keys-toolbar">
            <SegmentedControl size="xs" radius="xl" value={view} onChange={(x) => nav({ view: x as View })}
              data={[
                { value: "processors", label: `Processors${state === "ready" ? ` · ${processors.length}` : ""}` },
                { value: "instances", label: `Instances${state === "ready" ? ` · ${instances.length}` : ""}` },
                { value: "jobs", label: `Jobs${state === "ready" ? ` · ${jobRows.length}` : ""}` },
              ]} />
          </div>

          <div className="list-scroll" onClick={clearOnEmpty}>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                {view === "processors" ? (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    <PlainTh label="Processor" />
                    <PlainTh label="Reads" w={160} className="col-owner" />
                    <PlainTh label="Version" w={170} className="col-size" />
                    <PlainTh label="Seen" w={120} className="col-used" />
                  </Table.Tr>
                ) : view === "instances" ? (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    <PlainTh label="Instance" />
                    <PlainTh label="Image" w={140} className="col-owner" />
                    <PlainTh label="Jobs" w={80} className="col-keys" />
                    <PlainTh label="Seen" w={120} className="col-used" />
                  </Table.Tr>
                ) : (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    <PlainTh label="Document" />
                    <PlainTh label="Processor" w={170} className="col-owner" />
                    <PlainTh label="State" w={110} className="col-keys" />
                    <PlainTh label="When" w={120} className="col-used" />
                  </Table.Tr>
                )}
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && view === "processors" && processors.map((p) => (
                  <Table.Tr key={p.id} className={"drive-row" + (selected === p.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === p.id} aria-label={`Processor ${p.id}`} onClick={() => pick(p.id)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconCpu size={20} stroke={1.6} className="row-icon" />
                        <div style={{ minWidth: 0 }}>
                          <Text size="sm" fw={500} truncate>{p.name}</Text>
                          <Text size="xs" c="dimmed" truncate>{p.id}{p.image ? ` · ${p.image}` : ""}</Text>
                        </div>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner">
                      <Text size="sm" c="dimmed" truncate>{readsOf(p) || (convertsOf(p) ? "Converts only" : "—")}</Text>
                    </Table.Td>
                    <Table.Td className="col-size"><Text size="sm" c="dimmed" truncate>{p.version}</Text></Table.Td>
                    <Table.Td className="col-used">
                      {p.alive ? <Badge size="sm" variant="light" color="green">Running</Badge>
                        : <Text size="sm" c="dimmed"><TimeAgo iso={p.last_seen_at} never="No instance" /></Text>}
                    </Table.Td>
                  </Table.Tr>
                ))}
                {state === "ready" && view === "instances" && instances.map((i) => (
                  <Table.Tr key={i.id} className={"drive-row" + (selected === i.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === i.id} aria-label={`Instance ${i.id}`} onClick={() => pick(i.id)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconServer size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{i.id}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><Text size="sm" c="dimmed">{i.image}</Text></Table.Td>
                    <Table.Td className="col-keys"><Text size="sm" c="dimmed">{i.running_count} / {i.slots}</Text></Table.Td>
                    <Table.Td className="col-used">
                      {i.alive ? <Badge size="sm" variant="light" color="green">Up</Badge>
                        : <Badge size="sm" variant="light" color="gray">Offline</Badge>}
                    </Table.Td>
                  </Table.Tr>
                ))}
                {state === "ready" && view === "jobs" && jobRows.map((r) => (
                  <Table.Tr key={r.key} className={"drive-row" + (selected === r.key ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === r.key} onClick={() => pick(r.key)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        {"run" in r
                          ? <IconLoader2 size={20} stroke={1.6} className="row-icon" />
                          : <IconAlertTriangle size={20} stroke={1.6} className="row-icon" color="var(--mantine-color-red-6)" />}
                        <Text size="sm" fw={500} truncate>{docName("run" in r ? r.run.document : r.fail.document)}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner">
                      <Text size="sm" c="dimmed" truncate>{("run" in r ? r.run.processor_id : r.fail.processor_id) ?? "—"}</Text>
                    </Table.Td>
                    <Table.Td className="col-keys">
                      {"run" in r
                        ? <Badge size="sm" variant="light" color={r.run.lease_expired ? "orange" : "blue"}>
                            {r.run.lease_expired ? "Lease expired" : "Running"}
                          </Badge>
                        : <Badge size="sm" variant="light" color="red">Failed</Badge>}
                    </Table.Td>
                    <Table.Td className="col-used">
                      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                        {"run" in r ? elapsed(r.run.started_at) : r.fail.failed_at && <TimeAgo iso={r.fail.failed_at} />}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
                {(state !== "ready" || rows === 0) && (
                  <StateRow cols={cols} state={state} error={error} onRetry={load} errorTitle="Couldn't load processors"
                    empty={<ScreenState status="empty" plain
                      title={view === "processors" ? "No processor has announced itself"
                        : view === "instances" ? "No runner is up" : "Nothing running, nothing failed lately"}
                      hint={view === "jobs" ? undefined : "Uploads are accepted; processing waits until a container starts."} />} />
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={footText} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {proc ? (
              <ProcessorDetails p={proc} instances={instances.filter((i) => i.processor_ids.includes(proc.id))}
                counts={jobs?.counts[proc.id]} onClose={() => setDetailsOpen(false)}
                onRemove={() => setConfirming({
                  title: `Remove ${proc.id}?`, action: "Remove",
                  body: "Its row is deleted and jobs waiting for it fail. If its container starts again, it announces itself again.",
                  run: () => remove(proc.id),
                })} />
            ) : inst ? (
              <InstanceDetails i={inst} onClose={() => setDetailsOpen(false)} />
            ) : job ? (
              <JobDetails r={job} onClose={() => setDetailsOpen(false)} onChanged={() => { pick(null); void load(); }} />
            ) : (
              <Stack gap={0} className="details-stack">
                <Head icon={<IconCpu size={20} stroke={1.6} />} name="Processors" onClose={() => setDetailsOpen(false)} />
                <Section rule={false}>
                  <Text size="sm" c="dimmed">
                    Processors turn files into chunks. Each container announces what it reads when it starts,
                    and a processor is running while some instance hosting it keeps sending a heartbeat. What a
                    file is processed with is set under Processing presets.
                  </Text>
                </Section>
                {jobs && (
                  <Section title="Queue">
                    <Stack gap={8}>
                      {Object.entries(jobs.counts).map(([pid, by]) => (
                        <InfoRow key={pid} label={pid === "-" ? "No processor" : pid}>
                          <Text size="sm">{Object.entries(by).map(([s, n]) => `${s} ${n}`).join(" · ")}</Text>
                        </InfoRow>
                      ))}
                      {Object.keys(jobs.counts).length === 0 && <Text size="sm" c="dimmed">Nothing has been processed yet.</Text>}
                    </Stack>
                  </Section>
                )}
              </Stack>
            )}
          </aside>
        )}
      </div>
      <ConfirmModal c={confirming} onClose={() => setConfirming(null)} />
    </>
  );
}

function ProcessorDetails({ p, instances, counts, onClose, onRemove }: {
  p: Processor; instances: ProcessorInstance[]; counts?: Record<string, number>;
  onClose: () => void; onRemove: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconCpu size={20} stroke={1.6} />} name={p.name} onClose={onClose} />
      <Section rule={false}>
        <Stack gap={6}>
          {p.alive ? <Badge size="sm" variant="light" color="green">Running</Badge>
            : <Text size="sm" c="dimmed">Not running — jobs for it wait in the queue.</Text>}
          {p.description && <Text size="sm" c="dimmed">{p.description}</Text>}
        </Stack>
      </Section>
      <Section title="What it does">
        <Stack gap="sm">
          <InfoRow label="Id"><Text size="sm">{p.id}</Text></InfoRow>
          <InfoRow label="Reads"><Text size="sm">{readsOf(p) || "—"}</Text></InfoRow>
          <InfoRow label="Converts"><Text size="sm">{convertsOf(p) || "—"}</Text></InfoRow>
          <InfoRow label="Model" hint={["Rules that use it pick a model, are measured and cost credits"]}>
            <Text size="sm">{p.uses_model
              ? `Uses a model · ~${p.default_input_tokens_per_page ?? 0} in, `
                + `${p.default_output_tokens_per_page ?? 0} out per page by default`
              : "No"}</Text>
          </InfoRow>
          <InfoRow label="Version"><Text size="sm">{p.version}</Text></InfoRow>
          <InfoRow label="Image" hint={["The image that last announced it — start that container to run it"]}>
            <Text size="sm">{p.image ?? "—"}</Text>
          </InfoRow>
        </Stack>
      </Section>
      <Section title="Instances">
        <Stack gap={6}>
          {instances.map((i) => (
            <Group key={i.id} gap={8} wrap="nowrap">
              <Text size="sm" style={{ flex: 1 }} truncate>{i.id}</Text>
              <Text size="xs" c="dimmed">{i.running_count} / {i.slots}</Text>
              {i.alive ? <Badge size="xs" variant="light" color="green">Up</Badge>
                : <Badge size="xs" variant="light" color="gray">Offline</Badge>}
            </Group>
          ))}
          {instances.length === 0 && <Text size="sm" c="dimmed">None. Last seen <TimeAgo iso={p.last_seen_at} never="never" />.</Text>}
        </Stack>
      </Section>
      {counts && (
        <Section title="Jobs">
          <Text size="sm">{Object.entries(counts).map(([s, n]) => `${s} ${n}`).join(" · ")}</Text>
        </Section>
      )}
      {!p.alive && (
        <Section>
          <Button variant="light" color="red" radius="xl" size="xs" onClick={onRemove}>Remove processor</Button>
        </Section>
      )}
    </Stack>
  );
}

function InstanceDetails({ i, onClose }: { i: ProcessorInstance; onClose: () => void }) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconServer size={20} stroke={1.6} />} name={i.id} onClose={onClose} />
      <Section rule={false}>
        {i.alive ? <Badge size="sm" variant="light" color="green">Up</Badge>
          : <Text size="sm" c="dimmed">Offline — no heartbeat for over a minute. The row goes away after a day.</Text>}
      </Section>
      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Image"><Text size="sm">{i.image}</Text></InfoRow>
          <InfoRow label="Processors"><Text size="sm">{i.processor_ids.join(" · ")}</Text></InfoRow>
          <InfoRow label="Jobs" hint={["Running now / how many it runs at once"]}>
            <Text size="sm">{i.running_count} / {i.slots}</Text>
          </InfoRow>
          <InfoRow label="Started"><Text size="sm"><TimeAgo iso={i.started_at} /></Text></InfoRow>
          <InfoRow label="Last heartbeat"><Text size="sm"><TimeAgo iso={i.last_seen_at} /></Text></InfoRow>
        </Stack>
      </Section>
    </Stack>
  );
}

function JobDetails({ r, onClose, onChanged }: {
  r: { key: string; run: Running } | { key: string; fail: Failure }; onClose: () => void; onChanged: () => void;
}) {
  if ("run" in r) {
    const j = r.run;
    return (
      <Stack gap={0} className="details-stack">
        <Head icon={<IconLoader2 size={20} stroke={1.6} />} name={docName(j.document)} onClose={onClose} />
        <Section title="Running" rule={false}>
          <Stack gap="sm">
            <InfoRow label="Processor"><Text size="sm">{j.processor_id}</Text></InfoRow>
            <InfoRow label="Instance"><Text size="sm">{j.claimed_by}</Text></InfoRow>
            <InfoRow label="For"><Text size="sm">{elapsed(j.started_at)}</Text></InfoRow>
            <InfoRow label="Attempt"><Text size="sm">{j.attempts}</Text></InfoRow>
          </Stack>
          {j.lease_expired && (
            <Text size="xs" c="orange" mt="sm">
              Its lease ran out — the instance may have died. The job goes back to the queue on the next poll.
            </Text>
          )}
        </Section>
      </Stack>
    );
  }
  const f = r.fail;
  // Only a failed conversion is retried from here. Reprocessing is for the owner, who chooses
  // the preset and the cost.
  const canConvert = f.kind === "render" && f.rendition_format && f.folder_id;
  async function convertAgain() {
    try {
      await api(`/admin/documents/${f.document.id}/renditions/${f.rendition_format}`, { method: "POST" });
      toast("Conversion queued again.", "ok");
      onChanged();
    } catch (e) { toast(messageFor(e)); }
  }
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconAlertTriangle size={20} stroke={1.6} />} name={docName(f.document)} onClose={onClose} />
      <Section title="Failed" rule={false}>
        <Stack gap="sm">
          <InfoRow label="Job">
            <Text size="sm">{f.kind === "render" ? `Conversion to .${f.rendition_format}` : "Processing"}</Text>
          </InfoRow>
          <InfoRow label="Processor"><Text size="sm">{f.processor_id ?? "—"}</Text></InfoRow>
          <InfoRow label="When"><Text size="sm"><TimeAgo iso={f.failed_at} /></Text></InfoRow>
          <InfoRow label="Uploaded by">
            <Text size="sm">{f.uploaded_by ? f.uploaded_by.name || f.uploaded_by.username : "—"}</Text>
          </InfoRow>
          <InfoRow label="Reason"><Text size="sm" c="red" style={{ whiteSpace: "pre-wrap" }}>{f.error}</Text></InfoRow>
        </Stack>
        <Group gap="xs" mt="md">
          {f.folder_id
            ? <Button size="xs" variant="default" component={Link}
                to={`/admin/folders?folder=${f.folder_id}&select=${f.document.id}`}>Show in All documents</Button>
            : <Text size="xs" c="dimmed">The file is in the trash or deleted.</Text>}
          {canConvert && <Button size="xs" variant="default" onClick={convertAgain}>Convert again</Button>}
        </Group>
        {canConvert && (
          <Text size="xs" c="dimmed" mt="xs">
            Convert again after fixing the converter. The file isn't opened here — if it converts, its owner
            processes it again.
          </Text>
        )}
      </Section>
    </Stack>
  );
}
