import type {
  CandidateList,
  CostList,
  GoalOut,
  JobCreate,
  JobEventOut,
  JobList,
  JobOut,
  JobSpec,
  StepOut,
  SubjectOut,
} from '@/shared/api';

/** A wish of the user with the steps that carry it out. The wire models are the domain. */
export type Job = JobOut;
export type JobStep = StepOut;
export type JobPage = JobList;
export type JobEvent = JobEventOut;
export type JobState = JobOut['state'];
export type Goal = JobOut['goal'];
export type GoalSpec = GoalOut;
export type GoalOption = GoalOut['sources'][number]['options'][number];
export type SourceId = JobOut['sources'][number];
export type Depth = NonNullable<JobOut['depth']>;
export type Repeat = NonNullable<JobOut['repeat']>;
export type ErrorKind = NonNullable<StepOut['error_kind']>;
export type Candidate = SubjectOut;
export type Candidates = CandidateList['items'][number];
export type SourceCost = CostList['items'][number];
export type SourceProblem = NonNullable<SourceCost['problem']>;
export type JobRequest = JobSpec;
export type NewJob = JobCreate;

/** Whether nothing more will happen to the job or step. */
export function isOver(state: JobState): boolean {
  return ['succeeded', 'partial', 'failed', 'cancelled'].includes(state);
}
