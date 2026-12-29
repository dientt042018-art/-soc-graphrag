import { Button } from 'antd';
import { refKey, type EvidenceRef, type WorkspaceResult } from '../types/graphragTypes';

export type EvidenceTransfer = { response: string; evidence: EvidenceRef[]; target: string; environment: string };

export function ImportEvidence({ result, picked, transfer }: {
  result: WorkspaceResult; picked: EvidenceRef; transfer: (request: EvidenceTransfer) => void;
}) {
  const response = result.evidence_response_id, context = result.context;
  const allowed = result.importable_evidence?.some(ref => refKey(ref) === refKey(picked));
  if (picked.kind === 'aggregations') return <span>Thống kê có thể xem trong lượt hỏi.</span>;
  if (!response || !context || !allowed) return <span>Mục này chưa hỗ trợ thêm vào đồ thị.</span>;
  return <Button size="small" onClick={() => transfer({ response, evidence: [picked],
    target: context.graph_target_id, environment: context.environment_id })}>Chọn mục này để thêm</Button>;
}
