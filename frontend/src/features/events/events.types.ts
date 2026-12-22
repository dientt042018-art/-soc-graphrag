import type { EventFilters } from '../../shared/api/explorer.api';

export type EventSearch = { filters: EventFilters; limit: number; offset: number; previous: number[] };
