import { useForm } from '@tanstack/react-form';
import { useState } from 'react';
import type { ReactNode } from 'react';

import {
  Button,
  Checkbox,
  Combobox,
  CompletenessMark,
  ConfirmDialog,
  Cover,
  DataTable,
  Dialog,
  EmptyState,
  ErrorState,
  LoadMore,
  MultiSelect,
  Panel,
  ProgressBar,
  QueryView,
  RadioGroup,
  SearchField,
  Select,
  SourceBadge,
  Spinner,
  Status,
  Tabs,
  TextArea,
  TextField,
  TickMeter,
  useToast,
} from '@/shared/ui';
import type { Suggestion } from '@/shared/ui';

import styles from './kit-page.module.css';

const NAMES: readonly Suggestion[] = [
  { value: '1', label: 'Paper Lanterns', hint: '12 albums' },
  { value: '2', label: 'Night Harbour' },
];

function FormSample(): ReactNode {
  const [search, setSearch] = useState('');
  const form = useForm({
    defaultValues: {
      which: 'releases',
      sources: ['spotify'],
      artist: null as Suggestion | null,
      name: '',
      details: false,
      repeat: 'never' as 'never' | 'weekly',
    },
  });
  return (
    <div className={styles.row}>
      <form.Field name="which">
        {(field) => (
          <Select
            label="Which releases"
            hideLabel
            appearance="sentence"
            options={[
              { value: 'releases', label: 'All releases' },
              { value: 'albums', label: 'All albums' },
            ]}
            value={field.state.value}
            onValueChange={field.handleChange}
          />
        )}
      </form.Field>
      <form.Field name="name">
        {(field) => (
          <TextField
            label="Artist"
            hideLabel
            appearance="sentence"
            placeholder="Artist name"
            value={field.state.value}
            onValueChange={field.handleChange}
          />
        )}
      </form.Field>
      <form.Field name="sources">
        {(field) => (
          <MultiSelect
            label="Sources"
            hideLabel
            appearance="sentence"
            options={[
              { value: 'spotify', label: 'Spotify' },
              { value: 'discogs', label: 'Discogs' },
            ]}
            value={field.state.value}
            onValueChange={field.handleChange}
          />
        )}
      </form.Field>
      <form.Field name="artist">
        {(field) => (
          <Combobox
            label="Find an artist"
            suggestions={NAMES.filter(({ label }) =>
              label.toLowerCase().includes(search.toLowerCase()),
            )}
            onSearch={setSearch}
            value={field.state.value}
            onValueChange={field.handleChange}
          />
        )}
      </form.Field>
      <form.Field name="details">
        {(field) => (
          <Checkbox
            label="Track details"
            checked={field.state.value}
            onCheckedChange={field.handleChange}
          />
        )}
      </form.Field>
      <form.Field name="repeat">
        {(field) => (
          <RadioGroup
            label="Repeat"
            options={[
              { value: 'never', label: 'Never' },
              { value: 'weekly', label: 'Weekly' },
            ]}
            value={field.state.value}
            onValueChange={field.handleChange}
          />
        )}
      </form.Field>
    </div>
  );
}

function OverlaySample(): ReactNode {
  const [open, setOpen] = useState<'dialog' | 'confirm'>();
  const toast = useToast();
  const close = (): void => {
    setOpen(undefined);
  };
  return (
    <div className={styles.row}>
      <Button
        onClick={() => {
          setOpen('dialog');
        }}
      >
        Open dialog
      </Button>
      <Button
        variant="danger"
        onClick={() => {
          setOpen('confirm');
        }}
      >
        Cancel job
      </Button>
      <Button
        onClick={() => {
          toast({ title: 'Job added', description: 'It starts after the running one.' });
        }}
      >
        Show toast
      </Button>
      <Dialog
        open={open === 'dialog'}
        onOpenChange={close}
        title="Change the match"
        actions={
          <Button variant="primary" onClick={close}>
            Use this one
          </Button>
        }
      >
        <TextField label="Name" />
        <TextArea label="Note" />
      </Dialog>
      <ConfirmDialog
        open={open === 'confirm'}
        onOpenChange={close}
        title="Cancel the job?"
        description="What it has loaded stays."
        confirmLabel="Cancel job"
        onConfirm={close}
        danger
      />
    </div>
  );
}

const ROWS = [
  { name: 'Paper Lanterns', source: 'spotify', releases: 49, state: 'complete' },
  { name: 'Night Harbour', source: 'discogs', releases: 12, state: 'partial' },
] as const;

/** Every shared component in one place, for development and the accessibility tests. */
const MORE = {
  hasNextPage: true,
  isFetchingNextPage: false,
  isFetchNextPageError: false,
  error: null,
  fetchNextPage: () => undefined,
};

export function KitPage(): ReactNode {
  return (
    <div className={styles.page}>
      <h1>Components</h1>
      <Panel title="Buttons">
        <div className={styles.row}>
          <Button variant="primary">Start job</Button>
          <Button>Change</Button>
          <Button variant="danger">Delete</Button>
          <Button variant="quiet">Close</Button>
          <Button size="sm">Small</Button>
          <Button disabled>Disabled</Button>
        </div>
      </Panel>
      <Panel title="Fields">
        <FormSample />
      </Panel>
      <Panel title="Overlays">
        <OverlaySample />
      </Panel>
      <Panel title="Matrix" aside="2 rows">
        <Tabs
          label="Views"
          items={[
            {
              value: 'rows',
              label: 'Rows',
              content: (
                <DataTable
                  label="Sample artists"
                  rows={ROWS}
                  rowKey={({ name }) => name}
                  columns={[
                    { id: 'name', header: 'Name', cell: ({ name }) => <b>{name}</b> },
                    {
                      id: 'source',
                      header: 'Source',
                      cell: ({ source }) => <SourceBadge source={source} />,
                    },
                    {
                      id: 'releases',
                      header: 'Releases',
                      numeric: true,
                      cell: ({ releases, state }) => (
                        <>
                          {releases}
                          <CompletenessMark state={state} />
                        </>
                      ),
                    },
                  ]}
                />
              ),
            },
            {
              value: 'more',
              label: 'More',
              content: <LoadMore query={MORE} />,
            },
            {
              value: 'empty',
              label: 'Empty',
              content: <EmptyState title="No jobs">Start one to fill the catalog.</EmptyState>,
            },
          ]}
        />
      </Panel>
      <Panel title="Search and covers">
        <div className={styles.column}>
          <SearchField label="Search the sample" value="" onSearch={() => undefined} />
          <div className={styles.row}>
            <Cover src={null} of="Sample release" />
            <Cover src={null} of="Sample release" size="lg" />
          </div>
        </div>
      </Panel>
      <Panel title="States">
        <div className={styles.column}>
          <ProgressBar label="Spotify progress" done={37} total={100} />
          <ProgressBar label="Discogs progress" done={62} total={100} waiting />
          <ProgressBar label="Bandcamp progress" done={3} total={null} />
          <TickMeter value={3} max={10} />
          <TickMeter value={10} max={10} />
          <div className={styles.row}>
            <Status tone="ok">Finished</Status>
            <Status tone="warning">Waiting for quota</Status>
            <Status tone="danger">Failed</Status>
            <Status tone="muted">Queued</Status>
            <Spinner />
          </div>
          <ErrorState title="Could not load" message="The server did not answer." />
          <QueryView
            query={{
              data: 'Read before',
              error: new Error('No answer'),
              refetch: () => undefined,
            }}
            loading="Loading the sample"
            failure="Could not load the sample"
          >
            {(data) => <p>{data}</p>}
          </QueryView>
        </div>
      </Panel>
    </div>
  );
}
