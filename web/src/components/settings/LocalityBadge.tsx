import { Badge } from '../ui/Badge';
import type { Locality } from './llmHelpers';

export function LocalityBadge({
  locality,
  locked = false,
}: {
  locality: Locality | string;
  locked?: boolean;
}) {
  const isLocal = locality === 'local';
  return (
    <Badge tone={isLocal ? 'success' : 'cloud'}>
      {isLocal ? '本機' : locked ? '雲端 · 已鎖定' : '雲端'}
    </Badge>
  );
}
