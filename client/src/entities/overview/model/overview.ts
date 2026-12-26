import type {
  AttentionOut,
  BuildOut,
  JobBrief,
  OverviewOut,
  SourceOut,
  StepProgress,
} from '@/shared/api';

/**
 * The state of everything that moves, in one answer: the head of the queue, the sources, the
 * catalog build and what needs the user. The wire models are the domain: nothing is renamed.
 */
export type Overview = OverviewOut;
export type SourceState = SourceOut;
export type SourceWait = SourceOut['waiting'][number];
export type CatalogBuild = BuildOut;
export type Attention = AttentionOut;
export type ActiveJob = JobBrief;
export type ActiveStep = StepProgress;
