import { Alert, Button, Modal, Space } from 'antd';
import { useEffect, useRef, useState } from 'react';
import type { EvidenceTransfer } from '../../graphrag/components/ImportEvidence';
import { overlayId, type GraphState } from '../graphState';
import { investigation, type EvidenceBatch } from '../investigation.api';

export function EvidenceImport({ request, graph, graphId, title, compatible, busy, commit, dismiss }: {
  request: EvidenceTransfer; graph: GraphState; graphId?: string; title: string; compatible: boolean; busy: boolean;
  commit: (batch: EvidenceBatch) => void; dismiss: () => void;
}) {
  const [previewed, setPreviewed] = useState<{ batch: EvidenceBatch; graph: GraphState }>();
  const batch = previewed?.graph === graph ? previewed.batch : undefined;
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  async function preview() {
    if (!graphId || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setLoading(true);
    setMessage('');
    try {
      const result = await investigation<EvidenceBatch>(`/${graphId}/import`, 'POST',
        { response_id:request.response, evidence:request.evidence }, controller.signal);
      if (!controller.signal.aborted) setPreviewed({ batch:result, graph });
    } catch {
      if (!controller.signal.aborted) setMessage('Bằng chứng đã hết hạn, không còn xác minh được hoặc graph đích không phù hợp.');
    } finally {
      if (!controller.signal.aborted) {
        active.current = null;
        setLoading(false);
      }
    }
  }
  const ids = batch ? [...batch.events.map(e => e.props.record_id), ...batch.entities.map(e => e.props.entity_id)] : [];
  const existing = ids.filter(id => graph.nodes.has(id)).length;
  return <>
    <Alert type="info" title={compatible ? 'Bằng chứng Workspace đang chờ xác nhận' : 'Bằng chứng thuộc target hoặc môi trường khác'}
      description={graphId ? `Đích hiện tại · ${title}` : 'Tạo hoặc mở bản điều tra bằng thanh công cụ.'}
      action={<Space>
        <Button disabled={!compatible || !graphId || busy} loading={loading} onClick={preview}>Xem trước bản nhập</Button>
        <Button onClick={dismiss}>Bỏ lựa chọn</Button>
      </Space>} />
    {message && <Alert type="warning" title={message} />}
    <Modal title="Thêm bằng chứng Workspace" open={Boolean(batch)} okText="Thêm vào bản nháp" cancelText="Quay lại"
      onCancel={() => setPreviewed(undefined)} okButtonProps={{ disabled: busy || !batch }}
      onOk={() => {
        if (!batch) return;
        try { commit(batch); dismiss(); }
        catch { setPreviewed(undefined); setMessage('Bản nhập xung đột với pin, phiên bản hoặc giới hạn của canvas.'); }
      }}>
      <p>{ids.length - existing} node mới · {existing} đã có</p>
      <p>{batch?.relationships.filter(e => !graph.edges.has(e.props.rel_id)).length} cạnh vật lý mới ·
        {' '}{batch?.overlays.filter(o => !graph.overlays.has(overlayId(o))).length} overlay mới</p>
    </Modal>
  </>;
}
