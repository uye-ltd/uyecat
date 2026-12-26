import type {
  CatalogKind,
  CollaboratorPage,
  CompletenessOut,
  EditionOut,
  EditionRecordOut,
  EntryDetailOut,
  EntryOut,
  EntryPage,
  JobPrefill,
  LabelArtistPage,
  LibraryRelationOut,
  LinkOut,
  NamedOut,
  RawRecordOut,
  ReleaseDetailOut,
  ReleaseOut,
  ReleasePage,
  SearchOut,
  SourceCoverageOut,
  StatisticsOut,
  TrackDetailOut,
  TrackOut,
  TrackPage,
} from '@/shared/api';

/** The size of what is collected, and of the database that holds it. */
export type CollectionSize = StatisticsOut;
/** An album as a work, as the catalog lists it. */
export type Release = ReleaseOut;
export type ReleaseType = ReleaseOut['type'];
export type ReleaseList = ReleasePage;
export type ReleaseDetail = ReleaseDetailOut;
export type Edition = EditionOut;
export type EditionRecord = EditionRecordOut;
export type Track = TrackOut;
export type TrackList = TrackPage;
export type TrackDetail = TrackDetailOut;
export type RawRecord = RawRecordOut;
/** What a source record is a record of; a `group` is a release as a work. */
export type RecordKind = CatalogKind;
/** What an address can be followed to by the key of a source record. */
export type LookupKind = 'artist' | 'label' | 'group';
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
/** Filters by what the user has said of the entries; hidden ones are listed only alone. */
export interface OwnFiltered {
  readonly tag?: string | undefined;
  readonly favourite?: true | undefined;
  readonly hidden?: true | undefined;
}

export interface TrackQuery extends OwnFiltered {
  readonly q?: string | undefined;
}

export interface EntryQuery extends OwnFiltered {
  readonly q?: string | undefined;
  readonly source?: SourceId | undefined;
  readonly library?: 'followed' | 'saved' | 'former' | undefined;
  readonly collected?: 'all' | 'some' | 'none' | undefined;
  readonly sort: EntrySort;
}

export type ReleaseSort = 'name' | 'added' | 'year';

/** Which releases a list shows: all of them, or those of one artist or label. */
export interface ReleaseQuery extends OwnFiltered {
  readonly artistId?: number | undefined;
  readonly labelId?: number | undefined;
  /** With an artist: what it is credited on, or only heard on. */
  readonly role?: 'main' | 'appearance' | undefined;
  readonly type?: ReleaseType | undefined;
  readonly q?: string | undefined;
  readonly source?: SourceId | undefined;
  readonly saved?: boolean | undefined;
  readonly savedBefore?: boolean | undefined;
  readonly yearFrom?: number | undefined;
  readonly yearTo?: number | undefined;
  /** By year, the latest first, unless said otherwise. */
  readonly sort?: ReleaseSort | undefined;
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
  release(id: number): Promise<ReleaseDetail>;
  tracks(query: TrackQuery, cursor: string | null): Promise<TrackList>;
  track(id: number): Promise<TrackDetail>;
  /** The stored responses of a source record. */
  raw(kind: RecordKind, key: string): Promise<RawRecord[]>;
  /** The id the entry of a source record has now; `key` is `source:key`. */
  lookup(kind: LookupKind, key: string): Promise<number>;
}
