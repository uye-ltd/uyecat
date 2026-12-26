import type {
  Candidates,
  Goal,
  GoalSpec,
  Job,
  JobEvent,
  JobPage,
  JobRequest,
  NewJob,
  Repeat,
  SourceCost,
  SourceId,
} from './job';

/** Port for jobs: what can be asked for, the preview, the queue and what is done with it. */
export interface JobRepository {
  goals(): Promise<GoalSpec[]>;
  findCandidates(goal: Goal, sources: SourceId[], query: string): Promise<Candidates[]>;
  price(request: JobRequest): Promise<SourceCost[]>;
  create(job: NewJob): Promise<Job>;
  queue(): Promise<JobPage>;
  finished(offset: number, limit: number): Promise<JobPage>;
  repeats(): Promise<JobPage>;
  show(id: string): Promise<Job>;
  events(id: string): Promise<JobEvent[]>;
  /** Puts a job before another one, or last when `before` is null. */
  move(id: string, before: string | null): Promise<JobPage>;
  pause(id: string): Promise<Job>;
  resume(id: string): Promise<Job>;
  cancel(id: string): Promise<Job>;
  runAgain(id: string): Promise<Job>;
  setRepeat(id: string, repeat: Repeat | null): Promise<Job>;
}
