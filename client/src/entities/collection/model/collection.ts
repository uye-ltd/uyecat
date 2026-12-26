import type {
  CollaboratorPage,
  CompletenessOut,
  EntryDetailOut,
  EntryOut,
  EntryPage,
  JobPrefill,
  LabelArtistPage,
  LibraryRelationOut,
  LinkOut,
  NamedOut,
  ReleaseOut,
  ReleasePage,
  SearchOut,
  SourceCoverageOut,
  StatisticsOut,
} from '@/shared/api';

/** The size of what is collected, and of the database that holds it. */
export type CollectionSize = StatisticsOut;
/** An album as a work, as the catalog lists it. */
export type Release = ReleaseOut;
export type ReleaseType = ReleaseOut['type'];
export type ReleaseList = ReleasePage;
/** Artists and labels are listed and shown alike. */
export type EntryKind = 'artist' | 'label';
export type Entry = EntryOut;
export type EntryList = EntryPage;
export type EntryDetail = EntryDetailOut;
export type Named = NamedOut;
export type Coverage = SourceCoverageOut;
export type Completeness = CompletenessOut;
export type Prefill = JobPrefill;
export type LibraryRelation = LibraryRelationOut;
export type SourceRecord = LinkOut;
export type CollaboratorList = CollaboratorPage;
export type LabelArtistList = LabelArtistPage;
export type SearchResults = SearchOut;
export type SourceId = NamedOut['sources'][number];

export type EntrySort = 'name' | 'added' | 'releases';

/** Which artists or labels a list shows, and in what order. */
export interface EntryQuery {
  readonly q?: string | undefined;
  readonly source?: SourceId | undefined;
  readonly library?: 'followed' | 'saved' | 'former' | undefined;
  readonly collected?: 'all' | 'some' | 'none' | undefined;
  readonly sort: EntrySort;
}

/** The releases of one artist or label. */
export interface ReleaseQuery {
  readonly artistId?: number | undefined;
  readonly labelId?: number | undefined;
  /** With an artist: what it is credited on, or only heard on. */
  readonly role?: 'main' | 'appearance' | undefined;
  readonly type?: ReleaseType | undefined;
}

/** Port for the collection. A `cursor` is the `next_cursor` of the page before. */
export interface CollectionRepository {
  size(): Promise<CollectionSize>;
  recentReleases(limit: number): Promise<Release[]>;
  entries(kind: EntryKind, query: EntryQuery, cursor: string | null): Promise<EntryList>;
  entry(kind: EntryKind, id: number): Promise<EntryDetail>;
  releases(query: ReleaseQuery, cursor: string | null): Promise<ReleaseList>;
  collaborators(artistId: number, cursor: string | null): Promise<CollaboratorList>;
  labelArtists(labelId: number, cursor: string | null): Promise<LabelArtistList>;
  search(q: string, limit: number): Promise<SearchResults>;
  /** The id the entry of a source record has now; `key` is `source:key`. */
  lookup(kind: EntryKind, key: string): Promise<number>;
}
