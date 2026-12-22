import { explore, type ExplorerContext } from '../../shared/api/explorer.api';
import type { EventSearch } from './events.types';

export function findEvents(context: ExplorerContext, { filters, limit, offset }: EventSearch, signal: AbortSignal) {
  return explore({ operation: 'FindEvents', filters, limit, offset }, context, signal);
}
