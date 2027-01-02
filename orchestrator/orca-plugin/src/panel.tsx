import {
  atom,
  Badge,
  Box,
  Button,
  Callout,
  Collapsible,
  derived,
  EmptyState,
  Heading,
  IconButton,
  Input,
  Link,
  Markdown,
  plugin,
  read,
  Row,
  Select,
  set,
  Skeleton,
  Stack,
  Tab,
  Tabs,
  Text,
  update,
  type PanelContext
} from 'orca'
import type { Action, Board, Item } from './protocol'
import {
  asMarkdown,
  byEffort,
  byProject,
  elsewhere,
  headline,
  LATER,
  matches,
  minutesOf,
  outcomeOf,
  repliesFor,
  undoOf,
  withWords,
  type GroupBy,
  type Reply,
  type Section
} from './view'

type Settled = { outcome: string; undo: Action }

const EXPLAIN = "I don't have the context for this. What is it, and what do you need from me?"

const board = atom<Board | null>('board', null)
const loading = atom('loading', false)
const loadError = atom<string | null>('loadError', null)
const query = atom('query', '')
const tab = atom('tab', 'open')
const groupBy = atom<GroupBy>('groupBy', 'effort', { persist: 'plugin' })
/** Half-typed answers, kept when the panel closes. */
const drafts = atom<Record<string, string>>('drafts', {}, { persist: 'plugin' })
const expanded = atom<Record<string, boolean>>('expanded', {})
const folded = atom<Record<string, boolean>>('folded', {}, { persist: 'plugin' })
const pending = atom<Record<string, boolean>>('pending', {})
const problems = atom<Record<string, string>>('problems', {})
/** Items answered since the last reload stay in place, so the list never jumps and Undo is at hand. */
const settled = atom<Record<string, Settled>>('settled', {})
type Start = { step: 'looking' | 'launching' | 'started' } | { step: 'occupied'; workspaceId: string; live: string[] } | { step: 'failed'; reason: string }
const starts = atom<Record<string, Start>>('starts', {})
const confirmingAll = atom('confirmingAll', false)

const visibleItems = derived(() => (read(board)?.items ?? []).filter((item) => matches(item, read(query))))

function put<T>(map: typeof drafts | typeof expanded | typeof problems | typeof settled | typeof folded | typeof pending | typeof starts, key: string, value: T | undefined): void {
  update(map as ReturnType<typeof atom<Record<string, T>>>, (previous) => {
    const next = { ...previous }
    if (value === undefined) delete next[key]
    else next[key] = value
    return next
  })
}

async function reload(): Promise<void> {
  set(loading, true)
  try {
    const fresh = await plugin.request('board.get', undefined, { timeoutMs: 60_000 })
    set(board, fresh)
    set(settled, {})
    set(starts, {})
    set(loadError, null)
  } catch (error) {
    set(loadError, (error as Error).message)
  } finally {
    set(loading, false)
  }
}

async function send(action: Action): Promise<Item | null> {
  const { ref } = action
  put(pending, ref, true)
  put(problems, ref, undefined)
  try {
    const item = await plugin.request('item.act', action, { timeoutMs: 60_000 })
    // Answering a plan gate files it as an item, which gives it a new ref.
    update(board, (now) => now && { ...now, items: now.items.map((row) => (row.ref === ref ? item : row)) })
    return item
  } catch (error) {
    put(problems, ref, (error as Error).message)
    return null
  } finally {
    put(pending, ref, undefined)
  }
}

async function act(action: Action): Promise<void> {
  const item = await send(action)
  if (!item) return
  put(drafts, action.ref, undefined)
  put(settled, item.ref, { outcome: outcomeOf(action), undo: undoOf(action, item.ref) })
}

async function undo(action: Action): Promise<void> {
  if (await send(action)) put(settled, action.ref, undefined)
}

function press(item: Item, reply: Reply): void {
  const words = read(drafts)[item.ref] ?? ''
  if (reply.needsWords && !words.trim()) {
    put(problems, item.ref, 'Type what went wrong first.')
    return
  }
  void act({ op: 'answer', ref: item.ref, text: withWords(reply, words) })
}

function sendWords(item: Item, op: 'answer' | 'ask', fallback = ''): void {
  const text = (read(drafts)[item.ref] ?? '').trim() || fallback
  if (text) void act({ op, ref: item.ref, text })
}

async function takeRecommendations(items: Item[]): Promise<void> {
  set(confirmingAll, false)
  for (const item of items) await act({ op: 'answer', ref: item.ref, text: item.recommend as string })
}

async function launch(project: string, workspaceId: string): Promise<void> {
  put(starts, project, { step: 'launching' })
  try {
    await plugin.request('project.start', { project, workspaceId }, { timeoutMs: 60_000 })
    put(starts, project, { step: 'started' })
  } catch (error) {
    put(starts, project, { step: 'failed', reason: (error as Error).message })
  }
}

/** Two sessions in one folder overwrite each other's edits, so an open one needs a second press. */
async function start(project: string): Promise<void> {
  put(starts, project, { step: 'looking' })
  try {
    const { workspaceId, live } = await plugin.request('project.place', { project }, { timeoutMs: 60_000 })
    if (live.length > 0) put(starts, project, { step: 'occupied', workspaceId, live })
    else await launch(project, workspaceId)
  } catch (error) {
    put(starts, project, { step: 'failed', reason: (error as Error).message })
  }
}

export function setup(ctx: PanelContext): void {
  ctx.subscriptions.push(plugin.on('board.changed', (fresh) => set(board, fresh)))
  void reload()
}

function Facts({ item }: { item: Item }) {
  return (
    <Row gap="xs" wrap>
      <Text size="xs" weight="medium">
        {item.project}
      </Text>
      <Text size="xs" muted>
        {item.ref.startsWith('#') ? item.ref : (item.gate ?? '')}
      </Text>
      {item.hint ? (
        <Text size="xs" muted>
          {item.hint}
        </Text>
      ) : null}
      <Text size="xs" muted>
        {item.age}d
      </Text>
      {item.unblocks ? <Text size="xs" muted>{`unblocks ${item.unblocks}`}</Text> : null}
      {item.snoozedUntil && item.state === 'snoozed' ? <Badge>until {item.snoozedUntil}</Badge> : null}
    </Row>
  )
}

function Words({ item }: { item: Item }) {
  const { title, rest } = headline(item.body)
  const open = read(expanded)[item.ref] ?? false
  return (
    <Stack gap="xs">
      <Text weight="medium">{title}</Text>
      {open && rest ? <Markdown content={asMarkdown(rest)} /> : null}
      {rest ? (
        <Row>
          <Link onPress={() => put(expanded, item.ref, !open)}>{open ? 'Less' : 'More'}</Link>
        </Row>
      ) : null}
      {item.thread.map((entry, index) => (
        <Text key={`${item.ref}-said-${index}`} size="sm" muted={entry.by === 'user'}>
          {entry.by === 'user' ? 'You' : 'Claude'}: {entry.text}
        </Text>
      ))}
    </Stack>
  )
}

function AnswerBox({ item }: { item: Item }) {
  const busy = read(pending)[item.ref] ?? false
  const problem = read(problems)[item.ref]
  return (
    <Stack gap="xs">
      <Row gap="xs" wrap>
        {repliesFor(item).map((reply) => (
          <Button
            key={`${item.ref}-${reply.label}`}
            size="xs"
            variant={reply.recommended ? 'solid' : 'outline'}
            disabled={busy}
            onPress={() => press(item, reply)}
          >
            {reply.recommended ? `${reply.label} (recommended)` : reply.label}
          </Button>
        ))}
      </Row>
      <Input
        label={`Answer ${item.ref}`}
        labelHidden
        placeholder="Your answer, Enter to send"
        value={read(drafts)[item.ref] ?? ''}
        invalid={Boolean(problem)}
        disabled={busy}
        onChange={(value) => put(drafts, item.ref, value || undefined)}
        onSubmit={() => sendWords(item, 'answer')}
      />
      {problem ? (
        <Text size="xs" tone="danger">
          {problem}
        </Text>
      ) : null}
      <Row gap="xs" wrap>
        <Button
          size="xs"
          variant="ghost"
          tooltip="Sends your text as a question, or asks for the background"
          disabled={busy}
          onPress={() => sendWords(item, 'ask', EXPLAIN)}
        >
          Ask about it
        </Button>
        {item.state === 'snoozed' ? (
          <Button size="xs" variant="ghost" disabled={busy} onPress={() => void send({ op: 'snooze', ref: item.ref })}>
            Bring back
          </Button>
        ) : (
          <Select
            label={`Snooze ${item.ref}`}
            labelHidden
            placeholder="Later"
            value=""
            options={LATER}
            disabled={busy}
            onChange={(until) => void act({ op: 'snooze', ref: item.ref, until })}
          />
        )}
        {item.source === 'item' ? (
          <Button
            size="xs"
            variant="ghost"
            tooltip="Close it: no longer applies"
            disabled={busy}
            onPress={() => void act({ op: 'drop', ref: item.ref })}
          >
            Drop
          </Button>
        ) : null}
      </Row>
    </Stack>
  )
}

function SettledCard({ item, done }: { item: Item; done: Settled }) {
  const problem = read(problems)[item.ref]
  return (
    <Box key={item.ref} border padding="sm" radius="md" background="muted">
      <Row justify="between">
        <Stack gap="none">
          <Text size="xs" muted truncate>
            {item.project} {item.ref}: {headline(item.body).title}
          </Text>
          <Text size="sm">{done.outcome}</Text>
          {problem ? (
            <Text size="xs" tone="danger">
              {problem}
            </Text>
          ) : null}
        </Stack>
        <Button size="xs" variant="ghost" disabled={read(pending)[item.ref] ?? false} onPress={() => void undo(done.undo)}>
          Undo
        </Button>
      </Row>
    </Box>
  )
}

const ANSWERABLE = new Set<Item['state']>(['waiting', 'snoozed', 'backlog'])

function ItemCard({ item }: { item: Item }) {
  const done = read(settled)[item.ref]
  if (done) return <SettledCard item={item} done={done} />
  return (
    <Box key={item.ref} border padding="sm" radius="md" background="card">
      <Stack gap="xs">
        <Facts item={item} />
        <Words item={item} />
        {ANSWERABLE.has(item.state) ? <AnswerBox item={item} /> : null}
        {item.state === 'answered' ? (
          <Row>
            <Button
              size="xs"
              variant="ghost"
              disabled={read(pending)[item.ref] ?? false}
              onPress={() => void send({ op: 'retract', ref: item.ref })}
            >
              Take back
            </Button>
          </Row>
        ) : null}
      </Stack>
    </Box>
  )
}

function StartWork({ project, count }: { project: string; count: number }) {
  const state = read(starts)[project]
  if (state?.step === 'started') return <Text size="sm">{`Claude started on ${project}.`}</Text>
  if (state?.step === 'occupied') {
    return (
      <Callout tone="warning" title="A session is already open there">
        <Stack gap="xs">
          <Text size="sm">{state.live.join(', ')}</Text>
          <Text size="sm">
            A second one could overwrite its edits. You can tell the open one: run orch project {project}
          </Text>
          <Row gap="xs">
            <Button size="xs" variant="outline" onPress={() => void launch(project, state.workspaceId)}>
              Start anyway
            </Button>
            <Button size="xs" variant="ghost" onPress={() => put(starts, project, undefined)}>
              Cancel
            </Button>
          </Row>
        </Stack>
      </Callout>
    )
  }
  const busy = state?.step === 'looking' || state?.step === 'launching'
  return (
    <Stack gap="xs">
      <Row>
        <Button
          size="sm"
          variant="solid"
          icon="play"
          tooltip="Opens Claude in this project, adding the project to Orca if it is missing"
          disabled={busy}
          onPress={() => void start(project)}
        >
          {busy ? 'Starting…' : `Start Claude on ${count === 1 ? 'this' : `these ${count}`}`}
        </Button>
      </Row>
      {state?.step === 'failed' ? (
        <Text size="xs" tone="danger">
          {state.reason}
        </Text>
      ) : null}
    </Stack>
  )
}

function SectionView({ section, startable }: { section: Section; startable?: boolean }) {
  const minutes = minutesOf(section.items)
  return (
    <Collapsible
      key={section.key}
      title={`${section.title} (${section.items.length})`}
      description={minutes > 0 ? `about ${minutes} min` : undefined}
      open={read(folded)[section.key] ?? section.open}
      onChange={(open) => put(folded, section.key, open)}
    >
      <Stack gap="sm">
        {startable ? <StartWork project={section.title} count={section.items.length} /> : null}
        {section.items.map((item) => (
          <ItemCard key={item.ref} item={item} />
        ))}
      </Stack>
    </Collapsible>
  )
}

function Recommendations({ items }: { items: Item[] }) {
  const ready = items.filter((item) => item.recommend && !read(settled)[item.ref])
  if (ready.length < 2) return null
  if (!read(confirmingAll)) {
    return (
      <Row>
        <Button size="sm" variant="outline" onPress={() => set(confirmingAll, true)}>
          Take all {ready.length} recommendations
        </Button>
      </Row>
    )
  }
  return (
    <Callout title={`Send these ${ready.length} answers?`}>
      <Stack gap="xs">
        {ready.map((item) => (
          <Text key={`confirm-${item.ref}`} size="xs">
            {item.recommend}: {headline(item.body).title}
          </Text>
        ))}
        <Row gap="xs">
          <Button size="xs" variant="solid" onPress={() => void takeRecommendations(ready)}>
            Send all
          </Button>
          <Button size="xs" variant="ghost" onPress={() => set(confirmingAll, false)}>
            Cancel
          </Button>
        </Row>
      </Stack>
    </Callout>
  )
}

function Sections({ sections, empty, startable }: { sections: Section[]; empty: string; startable?: boolean }) {
  if (sections.length === 0) return <EmptyState title={empty} icon="check" />
  return (
    <Stack gap="sm">
      {sections.map((section) => (
        <SectionView key={section.key} section={section} startable={startable} />
      ))}
    </Stack>
  )
}

export default function Panel() {
  const loaded = read(board)
  const failure = read(loadError)
  const items = read(visibleItems)
  const justSettled = read(settled)
  const open = items.filter((item) => item.state === 'waiting' || justSettled[item.ref])
  const sent = items.filter((item) => item.state === 'answered')
  const rest = elsewhere(items.filter((item) => !justSettled[item.ref]))
  const waiting = open.filter((item) => !justSettled[item.ref]).length
  const noMatch = read(query) ? 'Nothing matches' : null
  return (
    <Stack gap="sm">
      <Row justify="between">
        <Row gap="xs">
          <Heading level={2}>Waiting on you</Heading>
          {loaded ? <Badge tone="accent">{waiting}</Badge> : null}
        </Row>
        <IconButton icon="refresh" label="Reload" size="sm" disabled={read(loading)} onPress={() => void reload()} />
      </Row>
      {failure ? (
        <Callout tone="danger" title="Could not load the board">
          <Text size="sm">{failure}</Text>
        </Callout>
      ) : null}
      {loaded ? (
        <Stack gap="sm">
          <Row gap="xs">
            <Input
              label="Filter"
              labelHidden
              type="search"
              placeholder="Filter by project or words"
              value={read(query)}
              onChange={(value) => set(query, value)}
            />
            <Select
              label="Group by"
              labelHidden
              value={read(groupBy)}
              options={[
                { value: 'effort', label: 'By effort' },
                { value: 'project', label: 'By project' }
              ]}
              onChange={(value) => set(groupBy, value as GroupBy)}
            />
          </Row>
          <Tabs label="Items" value={read(tab)} onChange={(value) => set(tab, value)}>
            <Tab value="open" label={`To answer (${waiting})`}>
              <Stack gap="sm">
                <Recommendations items={open} />
                <Sections
                  sections={read(groupBy) === 'effort' ? byEffort(open) : byProject(open)}
                  empty={noMatch ?? 'Nothing is waiting on you'}
                />
              </Stack>
            </Tab>
            <Tab value="sent" label={`Sent (${sent.length})`}>
              <Sections
                sections={byProject(sent)}
                startable
                empty={noMatch ?? 'No answers waiting for an agent'}
              />
            </Tab>
            <Tab value="rest" label="Everything else">
              <Sections sections={rest} empty={noMatch ?? 'Nothing else'} />
            </Tab>
          </Tabs>
        </Stack>
      ) : failure ? null : (
        <Skeleton lines={6} label="Loading the board" />
      )}
    </Stack>
  )
}
